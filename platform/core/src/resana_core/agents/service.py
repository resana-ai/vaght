"""Runs, steps, ledger, memory and autonomy profiles (the parts that are not the loop itself).

Core-executed runs are queued here and picked up by ``resana-core agents`` (see
:mod:`resana_core.agents.runtime`); product-executed runs (Ahanroba, Niroo) are registered here and
their product reports status, ledger entries and approvals.
"""

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, false, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.agents import approvals, policy
from resana_core.agents.definitions import AgentDefinition
from resana_core.agents.policy import AUTONOMY_MODES
from resana_core.ai import metrics, tracing
from resana_core.ai.config import AiLayerSettings
from resana_core.ai.pii import Masker
from resana_core.errors import conflict, forbidden, invalid, not_found
from resana_core.idempotency import fingerprint, hold, same
from resana_core.kit.ids import new_id
from resana_core.models import (
    AgentRun,
    AgentStep,
    Approval,
    AutonomyProfile,
    LedgerEntry,
    MemoryItem,
    PolicyGrant,
)
from resana_core.models.agents import TERMINAL_STATES

STEP_CHANNEL = "agent_steps"
RUN_CHANNEL = "agent_runs"
PRODUCT_STATES = (
    "running",
    "awaiting_approval",
    "succeeded",
    "failed",
    "cancelled",
    "budget_exhausted",
)
BUDGET_KEYS = ("max_steps", "max_tokens", "max_usd", "max_tool_calls")
LEDGER_TEXT = 2000
ERASED = "the account of the person this run acts for was erased"


def default_budget(settings: AiLayerSettings) -> dict[str, float]:
    return {
        "max_steps": settings.agents_default_max_steps,
        "max_tokens": settings.agents_default_max_tokens,
        "max_usd": settings.agents_default_max_usd,
        "max_tool_calls": settings.agents_default_max_tool_calls,
    }


def budget_for(
    settings: AiLayerSettings, definition: AgentDefinition, asked: dict[str, Any] | None
) -> dict[str, float]:
    """Settings, then the definition; a request may only lower a limit."""
    budget = {**default_budget(settings), **definition.budget}
    for key, value in (asked or {}).items():
        if key not in BUDGET_KEYS:
            raise invalid(f"unknown budget key {key}")
        if float(value) < 0:
            raise invalid(f"{key} cannot be negative")
        current = budget.get(key)
        budget[key] = float(value) if not current else min(float(value), current)
    return budget


def run_view(run: AgentRun, *, approvals: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": run.id,
        "run_id": run.id,
        "org_id": run.org_id,
        "product": run.product,
        "agent": run.agent,
        "executor": run.executor,
        "status": run.status,
        "status_reason": run.status_reason,
        "title": run.title,
        "subject": run.subject_ref,
        "requested_by": run.requested_by,
        "on_behalf_of": run.on_behalf_of,
        "autonomy": run.autonomy,
        "input": run.input,
        "output": run.output or None,
        "error": run.error,
        "usage": run.usage,
        "budget": run.budget,
        "steps": run.step_seq,
        "trace_id": run.trace_id,  # the OpenTelemetry trace of the whole run
        "pending_approvals": approvals or [],
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def step_view(step: AgentStep) -> dict[str, Any]:
    return {
        "seq": step.seq,
        "kind": step.kind,
        "payload": step.payload,
        "at": step.created_at.isoformat(),
    }


async def notify(session: AsyncSession, channel: str, value: str) -> None:
    await session.execute(text("SELECT pg_notify(:c, :v)"), {"c": channel, "v": value})


async def create_run(
    session: AsyncSession,
    settings: AiLayerSettings,
    *,
    org_id: str,
    definition: AgentDefinition,
    run_input: dict[str, Any],
    title: str | None,
    requested_by: str,
    on_behalf_of: str | None,
    autonomy: str | None,
    budget: dict[str, Any] | None,
    scopes: list[str],
    idempotency_key: str | None,
    product: str,
    status: str | None = None,
    subject: str | None = None,
    kind: str | None = None,
) -> tuple[AgentRun, bool]:
    """A new run, or the one ``idempotency_key`` already names when the request is the same
    (``422 idempotency_key_reused`` when it is not)."""
    digest = fingerprint(
        org_id=org_id,
        product=product,
        agent=definition.id,
        input=run_input,
        title=title,
        requested_by=requested_by,
        on_behalf_of=on_behalf_of,
        autonomy=autonomy,
        budget=budget,
        status=status,
        subject=subject,
        kind=kind,
    )
    if idempotency_key:
        await hold(session, f"agent-run:{org_id}:{product}", idempotency_key)
        existing = await session.scalar(
            select(AgentRun).where(
                AgentRun.org_id == org_id,
                AgentRun.product == product,
                AgentRun.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            same(
                existing.idempotency_hash,
                digest,
                what="agent run",
                key=idempotency_key,
                run_id=existing.id,
            )
            return existing, False
    if autonomy is not None and autonomy not in AUTONOMY_MODES:
        raise invalid("unknown autonomy mode", field="autonomy")
    now = datetime.now(UTC)
    core = definition.executor == "core"
    if not core and status is not None and status not in PRODUCT_STATES:
        raise invalid("unknown run status", field="status")
    run = AgentRun(
        id=new_id("run"),
        org_id=org_id,
        product=product,
        agent=definition.id,
        kind=(kind or "agent")[:60],
        executor=definition.executor,
        subject_ref=subject,
        requested_by=requested_by,
        on_behalf_of=on_behalf_of,
        status="queued" if core else (status or "running"),
        autonomy=autonomy or definition.autonomy or settings.agents_default_autonomy,
        title=(title or "")[:200] or None,
        input=run_input,
        output={},
        # a product's own run keeps whatever budget it reports; Core enforces only its own
        budget=budget_for(settings, definition, budget) if core else dict(budget or {}),
        usage={"tokens": 0, "cost_usd": 0.0, "tool_calls": 0, "model_calls": 0},
        scopes=scopes,
        step_seq=0,
        attempts=0,
        cancel_requested=False,
        idempotency_key=idempotency_key,
        idempotency_hash=digest if idempotency_key else None,
        trace_id=tracing.new_trace_id(),
        created_at=now,
        updated_at=now,
        started_at=None if core else now,
    )
    session.add(run)
    await session.flush()
    message = run_input.get("message") or run_input.get("goal")
    if message:
        await add_step(session, run, "user_message", {"content": str(message)}, consumed=False)
    if core:
        await notify(session, RUN_CHANNEL, run.id)
    return run, True


async def add_step(
    session: AsyncSession,
    run: AgentRun,
    kind: str,
    payload: dict[str, Any],
    *,
    consumed: bool = True,
) -> AgentStep:
    run.step_seq += 1
    step = AgentStep(
        run_id=run.id,
        seq=run.step_seq,
        kind=kind,
        payload=payload,
        consumed=consumed,
        created_at=datetime.now(UTC),
    )
    session.add(step)
    run.updated_at = step.created_at
    await session.flush()
    await notify(session, STEP_CHANNEL, f"{run.id}:{step.seq}")
    metrics.AGENT_STEPS.labels(run.agent, kind).inc()
    return step


async def finish(
    session: AsyncSession,
    run: AgentRun,
    status: str,
    *,
    output: dict[str, Any] | None = None,
    error: str | None = None,
    reason: str | None = None,
) -> None:
    now = datetime.now(UTC)
    run.status = status
    run.status_reason = reason
    if output is not None:
        run.output = output
    if error is not None:
        run.error = error[:4000]
    run.finished_at = now
    run.updated_at = now
    run.lease_owner = None
    run.lease_until = None
    await add_step(session, run, "status", {"status": status, "reason": reason})
    await outbox.emit(
        session,
        "core.agent.run_completed",
        key=run.id,
        org_id=run.org_id,
        data={
            "run_id": run.id,
            "org_id": run.org_id,
            "product": run.product,
            "agent": run.agent,
            "status": status,
            "reason": reason,
            "on_behalf_of": run.on_behalf_of,
            "steps": run.step_seq,
            "usage": run.usage,
        },
    )
    metrics.AGENT_RUNS.labels(run.agent, status).inc()
    tracing.end_run(
        run_id=run.id,
        trace_hex=run.trace_id,
        agent=run.agent,
        org_id=run.org_id,
        product=run.product,
        on_behalf_of=run.on_behalf_of,
        status=status,
        reason=reason,
        started=run.created_at,
        ended=now,
        usage=run.usage,
    )


async def get_run(session: AsyncSession, run_id: str, *, lock: bool = False) -> AgentRun:
    query = select(AgentRun).where(AgentRun.id == run_id)
    if lock:
        query = query.with_for_update()
    run = await session.scalar(query)
    if run is None:
        raise not_found("run")
    return run


async def pending_approvals(session: AsyncSession, run_id: str) -> list[str]:
    return list(
        (
            await session.scalars(
                select(Approval.id).where(Approval.run_id == run_id, Approval.status == "pending")
            )
        ).all()
    )


async def steps_after(
    session: AsyncSession, run_id: str, after: int, limit: int = 200
) -> list[AgentStep]:
    return list(
        (
            await session.scalars(
                select(AgentStep)
                .where(AgentStep.run_id == run_id, AgentStep.seq > after)
                .order_by(AgentStep.seq)
                .limit(limit)
            )
        ).all()
    )


async def update_product_run(
    session: AsyncSession,
    run: AgentRun,
    *,
    status: str | None,
    output: dict[str, Any] | None,
    error: str | None,
    usage: dict[str, Any] | None,
    title: str | None,
    reason: str | None,
) -> AgentRun:
    if run.executor != "product":
        raise conflict("Core runs this agent; only its product's runs are updated this way")
    if run.status in TERMINAL_STATES:
        if status in (None, run.status):
            return run
        raise conflict(f"the run is already {run.status}")
    if title is not None:
        run.title = title[:200]
    if usage:
        run.usage = {**run.usage, **usage}
    if status is not None and status not in PRODUCT_STATES:
        raise invalid("unknown run status", field="status")
    if status in TERMINAL_STATES:
        await finish(session, run, status, output=output, error=error, reason=reason)
        return run
    if output is not None:
        run.output = output
    if status is not None and status != run.status:
        run.status = status
        run.status_reason = reason
        await add_step(session, run, "status", {"status": status, "reason": reason})
    run.updated_at = datetime.now(UTC)
    return run


async def cancel(session: AsyncSession, settings: AiLayerSettings, run: AgentRun) -> AgentRun:
    if run.status in TERMINAL_STATES:
        return run
    if run.executor == "core" and run.status == "running":
        run.cancel_requested = True  # the worker stops at the next step
        run.updated_at = datetime.now(UTC)
        return run
    await finish(session, run, "cancelled", reason="cancelled by a person")
    # the approvals it waited on close like any decision, so their products hear of it
    pending = await session.scalars(
        select(Approval)
        .where(Approval.run_id == run.id, Approval.status == "pending")
        .order_by(Approval.created_at)
        .with_for_update()
    )
    for approval in pending.all():
        await approvals.withdraw(session, settings, approval, via="run_cancelled")
    return run


async def post_message(
    session: AsyncSession, run: AgentRun, content: str, *, author: str
) -> AgentStep:
    if not content.strip():
        raise invalid("the message is empty")
    if run.status == "cancelled":
        raise conflict("the run was cancelled")
    if run.on_behalf_of and not await policy.person_active(session, run.on_behalf_of):
        raise conflict(policy.PERSON_GONE)
    step = await add_step(
        session, run, "user_message", {"content": content, "author": author}, consumed=False
    )
    if run.executor == "core" and run.status in ("succeeded", "failed", "budget_exhausted"):
        run.status = "queued"
        run.finished_at = None
        run.status_reason = None
        await notify(session, RUN_CHANNEL, run.id)
    return step


async def end_for_erased_person(
    session: AsyncSession, settings: AiLayerSettings, user_id: str
) -> dict[str, int]:
    """Account erasure's hook (:func:`resana_core.services.erasure.erase` calls it in its own
    transaction): nothing an agent was doing for the person may start again once they are gone.

    Every run that acts for them or that they started and that has not ended is cancelled, so no
    worker, decision or message can queue it again (a worker in the middle of a step loses its
    lease and stops). Every approval still waiting that acts for them, that they asked for, or
    that belongs to one of those runs is cancelled, and its product hears ``cancelled`` through
    ``core.approval.decided``. One-shot grants an approval left for them are deleted. Their
    memory, autonomy profiles and connections are deleted by the erasure itself; runs, steps and
    the ledger stay as the org's record and keep only the tombstoned id."""
    runs = (
        await session.scalars(
            select(AgentRun)
            .where(
                AgentRun.status.not_in(TERMINAL_STATES),
                (AgentRun.on_behalf_of == user_id) | (AgentRun.requested_by == user_id),
            )
            .order_by(AgentRun.created_at)
            .with_for_update()
        )
    ).all()
    for run in runs:
        run.cancel_requested = True
        await finish(session, run, "cancelled", reason=ERASED)
    run_ids = [run.id for run in runs]
    waiting = (
        await session.scalars(
            select(Approval)
            .where(
                Approval.status == "pending",
                (Approval.on_behalf_of == user_id)
                | (Approval.requester_user_id == user_id)
                | (Approval.run_id.in_(run_ids) if run_ids else false()),
            )
            .order_by(Approval.created_at)
            .with_for_update()
        )
    ).all()
    for approval in waiting:
        await approvals.withdraw(session, settings, approval, via="erasure")
    grants = await session.execute(delete(PolicyGrant).where(PolicyGrant.subject == user_id))
    return {
        "agent_runs_cancelled": len(runs),
        "approvals_cancelled": len(waiting),
        "policy_grants": int(getattr(grants, "rowcount", 0) or 0),
    }


# ---- ledger -------------------------------------------------------------------------------------


def masked(value: Any) -> Any:
    """Personal data replaced by placeholders, and the mapping thrown away; long text is cut."""
    masker = Masker.new()
    clean = masker.mask_value(value)
    raw = json.dumps(clean, ensure_ascii=False, default=str)
    if len(raw) <= LEDGER_TEXT:
        return clean
    return {"truncated": raw[:LEDGER_TEXT]}


async def record(
    session: AsyncSession,
    *,
    org_id: str,
    product: str,
    action: str,
    tool_class: str | None,
    agent: str | None,
    run_id: str | None,
    on_behalf_of: str | None,
    reason: str | None,
    tool_input: Any,
    tool_output: Any,
    approval_id: str | None,
    cost: dict[str, Any] | None = None,
    source: str = "core",
    subject_ref: str | None = None,
    at: datetime | None = None,
) -> LedgerEntry:
    entry = LedgerEntry(
        id=new_id("led"),
        org_id=org_id,
        run_id=run_id,
        product=product,
        agent=agent,
        action=action[:160],
        tool_class=tool_class,
        on_behalf_of=on_behalf_of,
        reason=(reason or "")[:1000] or None,
        input=masked(tool_input) if isinstance(tool_input, dict) else {"value": masked(tool_input)},
        output=masked(tool_output)
        if isinstance(tool_output, dict)
        else {"value": masked(tool_output)},
        approval_id=approval_id,
        cost=cost or {},
        entry={"source": source, **({"subject_ref": subject_ref} if subject_ref else {})},
        at=at or datetime.now(UTC),
    )
    session.add(entry)
    await audit.record(
        session,
        org_id=org_id,
        product=product,
        actor={"type": "agent", "id": agent or "unknown", "on_behalf_of": on_behalf_of or ""},
        action=f"agent.{action}"[:120],
        subject=run_id,
        meta={"ledger_id": entry.id, "tool_class": tool_class, "approval_id": approval_id},
    )
    return entry


def ledger_view(entry: LedgerEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "run_id": entry.run_id,
        "product": entry.product,
        "agent": entry.agent,
        "action": entry.action,
        "tool_class": entry.tool_class,
        "on_behalf_of": entry.on_behalf_of,
        "reason": entry.reason,
        "input": entry.input,
        "output": entry.output,
        "approval_id": entry.approval_id,
        "cost": entry.cost,
        "at": entry.at.isoformat(),
    }


# ---- memory -------------------------------------------------------------------------------------


async def remember(
    session: AsyncSession,
    settings: AiLayerSettings,
    *,
    org_id: str,
    user_id: str,
    agent: str,
    key: str,
    value: str,
    source: str | None,
) -> MemoryItem:
    key = key.strip()[:200]
    if not key or not value.strip():
        raise invalid("memory needs a key and a value")
    now = datetime.now(UTC)
    item = await session.scalar(
        select(MemoryItem).where(
            MemoryItem.org_id == org_id,
            MemoryItem.user_id == user_id,
            MemoryItem.agent == agent,
            MemoryItem.key == key,
        )
    )
    if item is None:
        count = await session.scalar(
            select(func.count()).where(
                MemoryItem.org_id == org_id,
                MemoryItem.user_id == user_id,
                MemoryItem.agent == agent,
            )
        )
        if int(count or 0) >= settings.agents_memory_max_items:
            raise conflict("this agent's memory is full; forget something first")
        item = MemoryItem(
            id=new_id("mem"),
            org_id=org_id,
            user_id=user_id,
            agent=agent,
            key=key,
            value=value[:4000],
            source=source,
            created_at=now,
            updated_at=now,
        )
        session.add(item)
    else:
        item.value = value[:4000]
        item.source = source
        item.updated_at = now
    return item


async def recall(
    session: AsyncSession, *, org_id: str, user_id: str, agent: str | None, query: str | None
) -> list[MemoryItem]:
    stmt = select(MemoryItem).where(
        MemoryItem.org_id == org_id, MemoryItem.user_id.in_([user_id, ""])
    )
    if agent:
        stmt = stmt.where(MemoryItem.agent.in_([agent, "*"]))
    if query:
        like = f"%{query.strip()[:100]}%"
        stmt = stmt.where(MemoryItem.key.ilike(like) | MemoryItem.value.ilike(like))
    return list(
        (await session.scalars(stmt.order_by(MemoryItem.updated_at.desc()).limit(100))).all()
    )


def memory_view(item: MemoryItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "agent": item.agent,
        "key": item.key,
        "value": item.value,
        "source": item.source,
        "scope": "me" if item.user_id else "org",
        "updated_at": item.updated_at.isoformat(),
    }


async def forget(
    session: AsyncSession, *, org_id: str, user_id: str, item_id: str, manager: bool
) -> None:
    item = await session.get(MemoryItem, item_id)
    if item is None or item.org_id != org_id:
        raise not_found("memory")
    if item.user_id != user_id and not (manager and not item.user_id):
        raise forbidden("you can only delete what agents remember about you")
    await session.execute(delete(MemoryItem).where(MemoryItem.id == item_id))


# ---- autonomy profiles --------------------------------------------------------------------------


def profile_view(profile: AutonomyProfile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "agent": profile.agent,
        "scope": "me" if profile.user_id else "org",
        "mode": profile.mode,
        "caps": profile.caps,
        "updated_by": profile.updated_by,
        "updated_at": profile.updated_at.isoformat(),
    }


async def set_profile(
    session: AsyncSession,
    *,
    org_id: str,
    user_id: str,
    agent: str,
    mode: str,
    caps: dict[str, Any],
    actor: str,
) -> AutonomyProfile:
    if mode not in AUTONOMY_MODES:
        raise invalid("unknown autonomy mode", field="mode")
    clean_caps: dict[str, int] = {}
    for key, value in caps.items():
        if key not in ("outward_per_day", "write_per_day"):
            raise invalid(f"unknown cap {key}")
        if int(value) < 0:
            raise invalid(f"{key} cannot be negative")
        clean_caps[key] = int(value)
    now = datetime.now(UTC)
    profile = await session.scalar(
        select(AutonomyProfile).where(
            AutonomyProfile.org_id == org_id,
            AutonomyProfile.user_id == user_id,
            AutonomyProfile.agent == agent,
        )
    )
    previous = profile.mode if profile else None
    if profile is None:
        profile = AutonomyProfile(
            id=new_id("aup"),
            org_id=org_id,
            user_id=user_id,
            agent=agent,
            mode=mode,
            caps=clean_caps,
            updated_by=actor,
            updated_at=now,
        )
        session.add(profile)
    else:
        profile.mode = mode
        profile.caps = clean_caps
        profile.updated_by = actor
        profile.updated_at = now
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor},
        action="agent.autonomy_changed",
        subject=agent,
        meta={
            "scope": "me" if user_id else "org",
            "from": previous,
            "to": mode,
            "caps": clean_caps,
        },
    )
    return profile
