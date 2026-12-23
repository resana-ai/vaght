"""Core's agent runtime: the loop that drives Core-executed runs (``resana-core agents``).

A worker claims a runnable run with ``FOR UPDATE SKIP LOCKED`` and holds it with a lease it keeps
renewing; a run whose worker died is claimed again once the lease runs out. Everything the loop
does is written down as a step before the next thing happens, so a run picks up where it stopped:

1. Tool calls of the last assistant step that have no settled result go through the MCP gateway
   (:class:`resana_core.mcp.gateway.Gateway`) under the key ``<run>:<step>:<n>``. The gateway
   never runs a finished call twice and reports an interrupted outward or critical call instead of
   repeating it. A call that needs a person leaves the run ``awaiting_approval``; the decision
   queues it again.
2. A playbook's fixed steps become one assistant step the first time round.
3. Otherwise the model (route of the agent's definition, tools it may use) answers; its tool calls
   are step 1 of the next turn, and an answer without tool calls ends the run.

Budgets are checked against what the run really used: ``ai_calls`` rows (tokens, cost, model calls)
and ``agent_tool_calls`` rows, before each model call (with the prompt's estimated size and the
output cap that is left) and before each new tool call.
"""

import asyncio
import contextlib
import json
import os
import secrets
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import and_, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.agents import policy, service
from resana_core.agents.definitions import AgentDefinition, Playbook, render
from resana_core.ai import tracing
from resana_core.ai.router import ChatRequest
from resana_core.errors import ProblemError
from resana_core.mcp.gateway import Outcome, Principal, ToolSpec
from resana_core.models import AgentRun, AgentStep, AgentToolCall, AiCall, Approval
from resana_core.models.agents import TERMINAL_STATES

if TYPE_CHECKING:
    from resana_core.runtime import Runtime

log = structlog.get_logger(__name__)

NAME_SEPARATOR = (
    "__"  # model tool names allow [a-zA-Z0-9_-] only: kadr.send_offer -> kadr__send_offer
)


GONE = "the person this run acts for is no longer an active member of the organization"


class LeaseLostError(Exception):
    """Another worker holds the run now (or it was cancelled or finished meanwhile)."""


def model_name(tool: str) -> str:
    return tool.replace(".", NAME_SEPARATOR, 1)[:64]


@dataclass(slots=True)
class Call:
    key: str  # the call id the model sees and the gateway's idempotency suffix: <step>:<n>
    name: str
    arguments: dict[str, Any]
    error: str | None = None  # the model's arguments were not JSON


@dataclass(slots=True)
class Usage:
    tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0

    def view(self) -> dict[str, Any]:
        return {
            "tokens": self.tokens,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 8),
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
        }


@dataclass(slots=True)
class State:
    """A run as its steps tell it: the conversation so far and what is left to do."""

    run: AgentRun
    steps: list[AgentStep]
    results: dict[str, AgentStep] = field(default_factory=dict)  # call key -> latest result

    @property
    def last_assistant(self) -> AgentStep | None:
        return next((s for s in reversed(self.steps) if s.kind == "assistant"), None)

    def calls_of(self, step: AgentStep) -> list[Call]:
        return [
            Call(
                key=str(c["id"]),
                name=str(c["name"]),
                arguments=dict(c.get("arguments") or {}),
                error=c.get("error"),
            )
            for c in step.payload.get("tool_calls") or []
        ]

    def unsettled(self) -> list[Call]:
        step = self.last_assistant
        if step is None:
            return []
        out = []
        for call in self.calls_of(step):
            result = self.results.get(call.key)
            if result is None or result.payload.get("status") == "pending_approval":
                out.append(call)
        return out

    @property
    def planned(self) -> bool:
        return any(s.kind == "assistant" and s.payload.get("source") == "plan" for s in self.steps)

    @property
    def unconsumed(self) -> list[AgentStep]:
        return [s for s in self.steps if s.kind == "user_message" and not s.consumed]

    @property
    def has_conversation(self) -> bool:
        return any(s.kind == "user_message" for s in self.steps)

    @property
    def prompted(self) -> bool:
        return any(
            s.kind == "user_message" and s.payload.get("author") == "playbook" for s in self.steps
        )

    def messages(self, limit: int) -> list[dict[str, Any]]:
        """OpenAI-style messages; each assistant turn is followed by the results of its calls."""
        out: list[dict[str, Any]] = []
        for step in self.steps:
            if step.kind == "user_message":
                out.append({"role": "user", "content": str(step.payload.get("content") or "")})
            elif step.kind == "assistant":
                calls = self.calls_of(step)
                message: dict[str, Any] = {
                    "role": "assistant",
                    "content": str(step.payload.get("content") or "") or None,
                }
                if calls:
                    message["tool_calls"] = [
                        {
                            "id": c.key,
                            "type": "function",
                            "function": {
                                "name": model_name(c.name),
                                "arguments": json.dumps(c.arguments, ensure_ascii=False),
                            },
                        }
                        for c in calls
                    ]
                out.append(message)
                for call in calls:
                    result = self.results.get(call.key)
                    body = result.payload.get("outcome") if result is not None else None
                    text = json.dumps(body, ensure_ascii=False, default=str) if body else "{}"
                    out.append({"role": "tool", "tool_call_id": call.key, "content": text[:limit]})
        return out


def inputs_of(run: AgentRun) -> dict[str, Any]:
    nested = run.input.get("inputs")
    return {**run.input, **(nested if isinstance(nested, dict) else {})}


def system_prompt(definition: AgentDefinition, run: AgentRun, playbook: Playbook | None) -> str:
    parts = [definition.instructions.strip()]
    if playbook is not None:
        title = playbook.title.get("en") or playbook.id
        parts.append(f"This run follows the playbook “{title}”.")
    locale = str(run.input.get("locale") or "")
    if locale:
        parts.append(f"The person's language is {locale}; answer in it.")
    parts.append(f"Today is {datetime.now(UTC).date().isoformat()}.")
    return "\n\n".join(p for p in parts if p)


def outcome_view(key: str, outcome: Outcome, limit: int) -> dict[str, Any]:
    return {
        "call_id": key,
        "tool": outcome.tool,
        "tool_class": outcome.tool_class,
        "status": outcome.status,
        "approval_id": outcome.approval_id,
        "tool_call_id": outcome.tool_call_id,
        "outcome": outcome.payload(limit),
    }


async def usage_of(session: AsyncSession, run_id: str) -> Usage:
    """What the run really used, from the model call log and the tool call rows."""
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(AiCall.input_tokens), 0),
                func.coalesce(func.sum(AiCall.output_tokens), 0),
                func.coalesce(func.sum(AiCall.cost_usd), 0),
                func.count(AiCall.id),
            ).where(AiCall.run_id == run_id, AiCall.status == "ok")
        )
    ).one()
    tools = await session.scalar(
        select(func.count(AgentToolCall.id)).where(AgentToolCall.run_id == run_id)
    )
    return Usage(
        tokens=int(row[0]) + int(row[1]),
        input_tokens=int(row[0]),
        output_tokens=int(row[1]),
        cost_usd=float(row[2]),
        model_calls=int(row[3]),
        tool_calls=int(tools or 0),
    )


async def _first(*events: asyncio.Event, seconds: float | None = None) -> None:
    """Wait until one of the events is set (or ``seconds`` pass)."""
    waiters = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()


class AgentWorker:
    """Claims runnable Core runs and drives each until it ends or waits for a person."""

    def __init__(
        self, rt: Runtime, *, worker_id: str | None = None, concurrency: int | None = None
    ) -> None:
        self.rt = rt
        self.settings = rt.settings
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
        self.concurrency = concurrency or self.settings.agents_concurrency
        self.lease = timedelta(seconds=self.settings.agents_lease_seconds)
        self._driving: set[str] = set()
        self.stopping = False

    # ---- claiming ------------------------------------------------------------------------------

    async def claim(self) -> str | None:
        """One runnable run: queued, or running under a lease that ran out (its worker died)."""
        now = datetime.now(UTC)
        async with self.rt.sessionmaker() as session, session.begin():
            run = await session.scalar(
                select(AgentRun)
                .where(
                    AgentRun.executor == "core",
                    or_(
                        AgentRun.status == "queued",
                        and_(
                            AgentRun.status == "running",
                            or_(AgentRun.lease_until.is_(None), AgentRun.lease_until < now),
                        ),
                    ),
                    AgentRun.id.not_in(self._driving) if self._driving else true(),
                )
                .order_by(AgentRun.updated_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if run is None:
                return None
            recovered = run.status == "running"
            previous = run.lease_owner
            run.status = "running"
            run.lease_owner = self.id
            run.lease_until = now + self.lease
            run.started_at = run.started_at or now
            run.updated_at = now
            if recovered:
                run.attempts += 1
                await service.add_step(
                    session,
                    run,
                    "recovered",
                    {"worker": self.id, "previous_worker": previous, "attempt": run.attempts},
                )
                log.warning("agents.run_recovered", run=run.id, previous=previous, worker=self.id)
                if run.attempts > self.settings.agents_max_recoveries:
                    await service.finish(
                        session,
                        run,
                        "failed",
                        error="the run stopped unexpectedly too many times",
                        reason="recoveries exhausted",
                    )
                    return None
            return run.id

    async def run(self, stop: asyncio.Event) -> None:
        """Claim and drive runs until ``stop``; at most ``concurrency`` at a time."""
        wake = self.rt.ai.notifier.listen_for_runs()
        freed = asyncio.Event()
        tasks: set[asyncio.Task[None]] = set()

        def done(task: asyncio.Task[None]) -> None:
            tasks.discard(task)
            freed.set()

        log.info("agents.worker_started", worker=self.id, concurrency=self.concurrency)
        try:
            while not stop.is_set():
                if len(tasks) >= self.concurrency:
                    freed.clear()
                    await _first(freed, stop)
                    continue
                try:
                    run_id = await self.claim()
                except Exception:
                    log.exception("agents.claim_failed")
                    run_id = None
                if run_id is None:
                    wake.clear()
                    await _first(wake, stop, seconds=self.settings.agents_poll_seconds)
                    continue
                self._driving.add(run_id)
                task = asyncio.create_task(self._drive_slot(run_id))
                tasks.add(task)
                task.add_done_callback(done)
        finally:
            # drives stop after the step they are in (a tool call is not cut off midway if it
            # can be helped); whatever is still running after the grace period is cancelled
            self.stopping = True
            if tasks:
                await asyncio.wait(list(tasks), timeout=self.settings.agents_shutdown_seconds)
            for task in list(tasks):
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self._release_all()

    async def _drive_slot(self, run_id: str) -> None:
        try:
            await self.drive(run_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("agents.drive_failed", run=run_id)
            await self._retry_or_fail(run_id, exc)
        finally:
            self._driving.discard(run_id)

    async def _retry_or_fail(self, run_id: str, exc: Exception) -> None:
        """Something broke while driving: queue the run again at once, or fail it once it has
        broken too often (every step it finished is kept, so a retry continues from there)."""
        detail = exc.detail if isinstance(exc, ProblemError) else type(exc).__name__
        with contextlib.suppress(Exception):
            async with self._owned(run_id) as (session, run):
                run.attempts += 1
                await service.add_step(
                    session, run, "error", {"message": str(detail)[:500], "attempt": run.attempts}
                )
                if run.attempts > self.settings.agents_max_recoveries:
                    run.usage = (await usage_of(session, run_id)).view()
                    await service.finish(
                        session, run, "failed", error=str(detail), reason="the run kept failing"
                    )
                    return
                run.status = "queued"
                run.lease_owner = None
                run.lease_until = None

    async def _release_all(self) -> None:
        """On a clean stop, let another worker take our runs now rather than after the lease."""
        with contextlib.suppress(Exception):
            async with self.rt.sessionmaker() as session, session.begin():
                await session.execute(
                    update(AgentRun)
                    .where(AgentRun.lease_owner == self.id, AgentRun.status == "running")
                    .values(status="queued", lease_owner=None, lease_until=None)
                )

    async def _heartbeat(self, run_id: str, lost: asyncio.Event) -> None:
        interval = max(0.2, self.lease.total_seconds() / 3)
        while True:
            await asyncio.sleep(interval)
            async with self.rt.sessionmaker() as session, session.begin():
                result = await session.execute(
                    update(AgentRun)
                    .where(
                        AgentRun.id == run_id,
                        AgentRun.lease_owner == self.id,
                        AgentRun.status == "running",
                    )
                    .values(lease_until=datetime.now(UTC) + self.lease)
                    .returning(AgentRun.id)
                )
                if result.scalar_one_or_none() is None:
                    lost.set()
                    return

    @contextlib.asynccontextmanager
    async def _owned(self, run_id: str) -> AsyncIterator[tuple[AsyncSession, AgentRun]]:
        """A transaction on the run, only while this worker still holds it."""
        async with self.rt.sessionmaker() as session, session.begin():
            run = await session.scalar(
                select(AgentRun).where(AgentRun.id == run_id).with_for_update()
            )
            if run is None or run.lease_owner != self.id or run.status != "running":
                raise LeaseLostError(run_id)
            yield session, run

    # ---- driving -------------------------------------------------------------------------------

    async def drive(self, run_id: str) -> None:
        lost = asyncio.Event()
        beat = asyncio.create_task(self._heartbeat(run_id, lost))
        try:
            while not lost.is_set():
                if self.stopping or not await self._turn(run_id):
                    return
            log.info("agents.lease_lost", run=run_id, worker=self.id)
        except LeaseLostError:
            log.info("agents.lease_lost", run=run_id, worker=self.id)
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat

    async def _load(self, run_id: str) -> tuple[State, AgentDefinition | None]:
        async with self.rt.sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            if run is None or run.lease_owner != self.id or run.status != "running":
                raise LeaseLostError(run_id)
            steps = list(
                (
                    await session.scalars(
                        select(AgentStep).where(AgentStep.run_id == run_id).order_by(AgentStep.seq)
                    )
                ).all()
            )
        state = State(run=run, steps=steps)
        for step in steps:
            if step.kind == "tool_result":
                state.results[str(step.payload.get("call_id"))] = step
        registry = await self.rt.registry()
        return state, self.rt.ai.definitions.get(registry, run.agent)

    def principal(self, run: AgentRun, definition: AgentDefinition) -> Principal:
        return Principal(
            user_id=run.on_behalf_of or "",
            org_id=run.org_id,
            agent=run.agent,
            client_id="resana-core",
            scope=" ".join(run.scopes),
            product=run.product,
            run_id=run.id,
            autonomy=run.autonomy,
            default_autonomy=definition.autonomy,
            tools=definition.tools,
            locale=str(run.input.get("locale") or "en"),
        )

    async def _turn(self, run_id: str) -> bool:
        """Do the next thing the run needs; False once it ended or waits for someone."""
        state, definition = await self._load(run_id)
        run = state.run
        with tracing.turn_span(
            run_id=run.id,
            trace_hex=run.trace_id,
            agent=run.agent,
            org_id=run.org_id,
            product=run.product,
            on_behalf_of=run.on_behalf_of,
            worker=self.id,
            attempt=run.attempts,
        ):
            return await self._advance(state, definition)

    async def _advance(self, state: State, definition: AgentDefinition | None) -> bool:
        run = state.run
        run_id = run.id
        if run.cancel_requested:
            await self._end(run_id, "cancelled", reason="cancelled by a person")
            return False
        if definition is None or definition.executor != "core":
            await self._end(run_id, "failed", error=f"there is no Core agent {run.agent}")
            return False
        if not run.on_behalf_of:
            await self._end(run_id, "failed", error="the run acts for nobody")
            return False
        async with self.rt.sessionmaker() as session:
            member = await policy.acts_for(session, run.org_id, run.on_behalf_of)
        if not member:
            await self._end(run_id, "failed", error=GONE, reason=GONE)
            return False
        playbook = definition.playbook(str(run.input.get("playbook") or "") or None)
        pending = state.unsettled()
        if pending:
            return await self._settle(state, definition, playbook, pending)
        if playbook is not None and playbook.prompt and not state.prompted:
            text = render(playbook.prompt, inputs_of(run))
            async with self._owned(run_id) as (session, owned):
                await service.add_step(
                    session,
                    owned,
                    "user_message",
                    {"content": text, "author": "playbook"},
                    consumed=False,
                )
            return True
        if playbook is not None and playbook.steps and not state.planned:
            await self._plan(run_id, playbook, inputs_of(run))
            return True
        if not state.has_conversation:
            await self._finish_plan(state)
            return False
        last = state.last_assistant
        if last is not None and not state.calls_of(last) and not state.unconsumed:
            await self._end(run_id, "succeeded", output={"answer": last.payload.get("content")})
            return False
        return await self._think(state, definition, playbook)

    async def _plan(self, run_id: str, playbook: Playbook, inputs: dict[str, Any]) -> None:
        async with self._owned(run_id) as (session, run):
            seq = run.step_seq + 1
            calls = [
                {
                    "id": f"{seq}:{n}",
                    "name": step.tool,
                    "arguments": render(step.arguments, inputs),
                    "reason": render(step.reason, inputs) or None,
                }
                for n, step in enumerate(playbook.steps)
            ]
            title = playbook.title.get("en") or playbook.id
            await service.add_step(
                session,
                run,
                "assistant",
                {"source": "plan", "playbook": playbook.id, "content": title, "tool_calls": calls},
            )

    async def _finish_plan(self, state: State) -> None:
        """A playbook of fixed steps only ends with their results."""
        step = state.last_assistant
        if step is None:
            await self._end(
                state.run.id, "failed", error="nothing to do: give a message, a goal or a playbook"
            )
            return
        results = []
        for call in state.calls_of(step):
            result = state.results.get(call.key)
            body = result.payload if result is not None else {}
            results.append({"tool": call.name, **(body.get("outcome") or {})})
        failed = next((r for r in results if r.get("status") != "ok"), None)
        if failed is None:
            await self._end(state.run.id, "succeeded", output={"results": results})
            return
        status = "cancelled" if failed.get("status") == "rejected" else "failed"
        await self._end(
            state.run.id,
            status,
            output={"results": results},
            error=str(failed.get("message") or failed.get("status")),
            reason=f"{failed['tool']}: {failed.get('status')}",
        )

    async def _settle(
        self,
        state: State,
        definition: AgentDefinition,
        playbook: Playbook | None,
        pending: list[Call],
    ) -> bool:
        """Run the open calls of the last assistant step, in order, until one waits for a person.

        A plan stops at the first call that did not succeed; a model sees every result."""
        run = state.run
        step = state.last_assistant
        if step is None:  # pending calls always come from an assistant step
            return False
        plan_only = step.payload.get("source") == "plan" and not (playbook and playbook.prompt)
        principal = self.principal(run, definition)
        limit = self.settings.agents_tool_result_chars
        reasons = {str(c.get("id")): c.get("reason") for c in step.payload.get("tool_calls") or []}
        for index, call in enumerate(pending):
            async with self.rt.sessionmaker() as session:
                if run.cancel_requested or (
                    await session.scalar(
                        select(AgentRun.cancel_requested).where(AgentRun.id == run.id)
                    )
                ):
                    await self._end(run.id, "cancelled", reason="cancelled by a person")
                    return False
                key = f"{run.id}:{call.key}"
                known = await session.scalar(
                    select(AgentToolCall.id).where(AgentToolCall.idempotency_key == key)
                )
                used = await usage_of(session, run.id)
            cap = int(run.budget.get("max_tool_calls") or 0)
            if known is None and cap and used.tool_calls >= cap:
                await self._end(
                    run.id, "budget_exhausted", reason=f"tool call budget of {cap} used up"
                )
                return False
            if call.error:
                outcome = Outcome("error", call.name, "read", message=call.error)
            else:
                reason = reasons.get(call.key) or (
                    str(step.payload.get("content") or "")[:2000] or None
                )
                try:
                    outcome = await self.rt.ai.tools.call(
                        principal,
                        call.name,
                        call.arguments,
                        call_id=call.key,
                        step_seq=step.seq,
                        reason=reason,
                    )
                except ProblemError as exc:  # e.g. an approval the arguments cannot make
                    outcome = Outcome("error", call.name, "read", message=exc.detail)
            await self._record(run.id, call, outcome, limit)
            if outcome.status == "pending_approval":
                return await self._await_approval(run.id, outcome)
            if plan_only and outcome.status != "ok":
                # fixed steps depend on each other: the rest is not attempted
                for rest in pending[index + 1 :]:
                    skipped = Outcome(
                        "skipped", rest.name, "read", message=f"{call.name} did not succeed"
                    )
                    await self._record(run.id, rest, skipped, limit)
                break
        return True

    async def _record(self, run_id: str, call: Call, outcome: Outcome, limit: int) -> None:
        async with self._owned(run_id) as (session, run):
            payload = outcome_view(call.key, outcome, limit)
            await service.add_step(session, run, "tool_result", payload)
            run.usage = (await usage_of(session, run_id)).view()

    async def _await_approval(self, run_id: str, outcome: Outcome) -> bool:
        """Wait for the person unless they already decided while the call was being made."""
        async with self._owned(run_id) as (session, run):
            still = await session.scalar(
                select(AgentToolCall.status).where(AgentToolCall.id == outcome.tool_call_id)
            )
            if still != "pending_approval":
                return True
            run.status = "awaiting_approval"
            run.status_reason = f"waiting for approval of {outcome.tool}"
            run.lease_owner = None
            run.lease_until = None
            await service.add_step(
                session,
                run,
                "status",
                {
                    "status": "awaiting_approval",
                    "approval_id": outcome.approval_id,
                    "tool": outcome.tool,
                },
            )
        return False

    async def _think(
        self, state: State, definition: AgentDefinition, playbook: Playbook | None
    ) -> bool:
        run = state.run
        router = self.rt.ai.router
        if not router.configured:
            await self._end(run.id, "failed", error="no model is configured for agents")
            return False
        principal = self.principal(run, definition)
        specs = await self.rt.ai.tools.tools(principal)
        names = {model_name(s.name): s.name for s in specs}
        tools = [self._tool(spec) for spec in specs]
        messages = [
            {"role": "system", "content": system_prompt(definition, run, playbook)},
            *state.messages(self.settings.agents_tool_result_chars),
        ]
        async with self.rt.sessionmaker() as session:
            used = await usage_of(session, run.id)
        stop = self._over_budget(run, used)
        request = ChatRequest(
            messages=messages,
            route=definition.route,
            tools=tools or None,
            product=run.product,
            org_id=run.org_id,
            run_id=run.id,
            prompt_id=f"agents/{run.agent}",
        )
        if stop is None:
            room = self.settings.agents_max_output_tokens
            cap = int(run.budget.get("max_tokens") or 0)
            if cap:
                room = min(room, cap - used.tokens - request.prompt_tokens())
            if room < self.settings.agents_min_output_tokens:
                stop = f"token budget of {cap} would be exceeded by the next model call"
            request.max_tokens = room
        if stop is not None:
            await self._end(run.id, "budget_exhausted", reason=stop)
            return False
        try:
            result, call_log_id = await self.rt.ai.gateway.chat(request, operation="agent")
        except ProblemError as exc:
            if exc.status == 402:
                await self._end(run.id, "budget_exhausted", reason=exc.detail)
            else:
                await self._end(run.id, "failed", error=exc.detail or "no model answered")
            return False
        calls = []
        async with self._owned(run.id) as (session, owned):
            seq = owned.step_seq + 1
            for n, raw in enumerate(result.tool_calls):
                function = raw.get("function") or {}
                safe = str(function.get("name") or "")
                name = names.get(safe) or safe.replace(NAME_SEPARATOR, ".", 1)
                item: dict[str, Any] = {"id": f"{seq}:{n}", "name": name, "arguments": {}}
                try:
                    parsed = json.loads(function.get("arguments") or "{}")
                    item["arguments"] = parsed if isinstance(parsed, dict) else {}
                except ValueError:
                    item["error"] = "the arguments were not valid JSON"
                calls.append(item)
            await service.add_step(
                session,
                owned,
                "assistant",
                {
                    "source": "model",
                    "content": result.text,
                    "tool_calls": calls,
                    "model": result.model,
                    "call_log_id": call_log_id,
                },
            )
            consumed = [s.id for s in state.unconsumed]
            if consumed:
                await session.execute(
                    update(AgentStep).where(AgentStep.id.in_(consumed)).values(consumed=True)
                )
            owned.usage = (await usage_of(session, run.id)).view()
        return True

    def _tool(self, spec: ToolSpec) -> dict[str, Any]:
        description = f"{spec.description}\n[class: {spec.tool_class}]".strip()
        return {
            "type": "function",
            "function": {
                "name": model_name(spec.name),
                "description": description[:1024],
                "parameters": spec.input_schema or {"type": "object", "properties": {}},
            },
        }

    def _over_budget(self, run: AgentRun, used: Usage) -> str | None:
        budget = run.budget
        steps = int(budget.get("max_steps") or 0)
        if steps and used.model_calls >= steps:
            return f"step budget of {steps} model calls used up"
        tokens = int(budget.get("max_tokens") or 0)
        if tokens and used.tokens >= tokens:
            return f"token budget of {tokens} used up"
        usd = float(budget.get("max_usd") or 0)
        if usd and used.cost_usd >= usd:
            return f"cost budget of {usd} USD used up"
        return None

    async def _end(
        self,
        run_id: str,
        status: str,
        *,
        output: dict[str, Any] | None = None,
        error: str | None = None,
        reason: str | None = None,
    ) -> None:
        async with self._owned(run_id) as (session, run):
            run.usage = (await usage_of(session, run_id)).view()
            await service.finish(session, run, status, output=output, error=error, reason=reason)
            if status in TERMINAL_STATES:
                await session.execute(
                    update(Approval)
                    .where(Approval.run_id == run_id, Approval.status == "pending")
                    .values(status="cancelled", decided_at=datetime.now(UTC))
                )
