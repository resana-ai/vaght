"""One place where an agent's tool call is resolved, checked, sent for approval or executed, and
written down. ``/mcp`` and Core's agent runtime both go through :class:`Gateway`.

- Tools are Core's own (``core.*``, :mod:`resana_core.mcp.core_tools`) and every product's, named
  ``<product>.<tool>``; a product's tools come from its MCP server (:mod:`.federation`).
- A tool's class is the product manifest's, else its MCP annotations (:meth:`Registry.tool_class`).
  A Core tool may decide the class of each call from its arguments (``CoreTool.classify``):
  ``core.run_code`` is ``read`` with no network and ``outward`` once it asks for any.
- Policy (:func:`resana_core.agents.policy.check`) decides allow, approval or deny for the person,
  the agent and the class. An approval is an :class:`Approval` with the proposed arguments as its
  payload; once a person approves, the same call (same run step, or the same arguments outside a
  run) executes what they approved, edits included, exactly once.
- Every call is an :class:`AgentToolCall`; in a run its key is ``<run>:<call id>`` so a run that
  is resumed after a crash never repeats a finished call. Anything above ``read`` that ran is in
  the ledger.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any

import structlog
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import scopes as core_scopes
from resana_core.agents import approvals, policy, service
from resana_core.agents.approvals import ApprovalRequest
from resana_core.ai import metrics, tracing
from resana_core.errors import ProblemError
from resana_core.i18n import Translator
from resana_core.kit.ids import new_id
from resana_core.mcp import identifiers
from resana_core.mcp.federation import Federation, ProductUnavailableError, RemoteTool
from resana_core.mcp.tokens import delegated_token
from resana_core.models import AgentToolCall, Approval, PolicyGrant
from resana_core.registry import Registry
from resana_core.services.oauth import OAuthError

if TYPE_CHECKING:
    from resana_core.runtime import Runtime

log = structlog.get_logger(__name__)

DONE = "executed"
INTERRUPTED = "interrupted"
VERDICTS = {
    "rejected": "a person rejected this action",
    "changes_requested": "a person asked for changes before this action is taken",
    "expired": "nobody decided in time, so the action was not taken",
    "cancelled": "the request for approval was cancelled",
}


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    product: str
    tool: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    tool_class: str
    title: str | None = None
    output_schema: dict[str, Any] | None = None

    def mcp(self) -> Tool:
        hints = self.annotations
        return Tool(
            name=self.name,
            title=self.title,
            description=f"{self.description}\n\n[class: {self.tool_class}]".strip(),
            input_schema=self.input_schema or {"type": "object"},
            output_schema=self.output_schema,
            annotations=ToolAnnotations(
                title=self.title,
                read_only_hint=hints.get("readOnlyHint", self.tool_class == "read"),
                destructive_hint=hints.get("destructiveHint", self.tool_class == "critical"),
                idempotent_hint=hints.get("idempotentHint"),
                open_world_hint=hints.get(
                    "openWorldHint", self.tool_class in ("outward", "critical")
                ),
            ),
        )


@dataclass(slots=True)
class Principal:
    """Who a tool call is for: the person, their organization and the agent acting for them."""

    user_id: str
    org_id: str
    agent: str
    client_id: str
    scope: str = ""
    product: str = "core"
    run_id: str | None = None
    autonomy: str | None = None  # a run's autonomy: it can only make the profile stricter
    default_autonomy: str | None = None
    tools: tuple[str, ...] = ()  # globs an agent definition allows; empty allows every tool
    locale: str = "en"
    act: dict[str, Any] | None = None

    def allows(self, name: str) -> bool:
        return not self.tools or any(fnmatchcase(name, p) for p in self.tools)

    def lacks_scope(self, name: str) -> str | None:
        """The scope a Core tool needs that this principal's token does not hold, if any."""
        needed = core_scopes.TOOL_SCOPES.get(name)
        if needed and core_scopes.missing([needed], self.scope.split()):
            return needed
        return None

    def may_use_product(self, product: str) -> bool:
        """Whether any allowed glob can name one of the product's tools."""
        return (
            not self.tools
            or any(fnmatchcase(product, p.split(".", 1)[0]) for p in self.tools if "." in p)
            or any(fnmatchcase(f"{product}.", p) for p in self.tools)
        )

    def subject(self) -> dict[str, Any]:
        """The subject of an RFC 8693 exchange for a product's MCP server."""
        out: dict[str, Any] = {
            "sub": self.user_id,
            "scope": self.scope,
            "org_id": self.org_id,
            "client_id": self.client_id,
            "azp": self.client_id,
            "agent_id": self.agent,
        }
        if self.act:
            out["act"] = self.act
        return out


@dataclass(slots=True)
class Outcome:
    status: str  # ok | error | pending_approval | denied | rejected
    tool: str
    tool_class: str
    result: Any = None
    message: str | None = None
    approval_id: str | None = None
    tool_call_id: str | None = None
    error: str | None = None  # a machine-readable reason, e.g. insufficient_scope
    scope: str | None = None  # with insufficient_scope: the scope the call needs

    @property
    def failed(self) -> bool:
        return self.status in ("error", "denied", "rejected")

    def payload(self, limit: int | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status, "tool": self.tool}
        if self.error:
            out["error"] = self.error
        if self.scope:
            out["scope"] = self.scope
        if self.message:
            out["message"] = self.message
        if self.approval_id:
            out["approval_id"] = self.approval_id
        if self.result is not None:
            out["result"] = self.result
        if limit:
            raw = json.dumps(out, ensure_ascii=False, default=str)
            if len(raw) > limit:
                out["result"] = {"truncated": raw[:limit]}
        return out

    def mcp(self, limit: int | None = None) -> CallToolResult:
        body = self.payload(limit)
        structured = body if self.status != "ok" else self.result
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(body, ensure_ascii=False))],
            structured_content=structured if isinstance(structured, dict) else None,
            is_error=self.failed,
        )


@dataclass(slots=True)
class ToolContext:
    session: AsyncSession
    rt: Runtime
    principal: Principal
    gateway: Gateway


Handler = Callable[[ToolContext, dict[str, Any]], Awaitable[Any]]
Classifier = Callable[["Runtime", dict[str, Any]], str]


@dataclass(frozen=True, slots=True)
class CoreTool:
    spec: ToolSpec
    handler: Handler
    transactional: bool = True  # False: the handler holds no database transaction while it works
    # the class of one call, from its arguments (raises ProblemError for arguments it refuses);
    # None: always spec.tool_class
    classify: Classifier | None = None


def _remote_spec(registry: Registry, remote: RemoteTool) -> ToolSpec:
    return ToolSpec(
        name=remote.full_name,
        product=remote.product,
        tool=remote.name,
        title=remote.title,
        description=remote.description,
        input_schema=remote.input_schema,
        output_schema=remote.output_schema,
        annotations=remote.annotations,
        tool_class=registry.tool_class(remote.product, remote.name, remote.annotations),
    )


def _result_of(result: CallToolResult) -> tuple[bool, Any]:
    texts = [c.text for c in result.content if isinstance(c, TextContent)]
    if result.structured_content is not None:
        value: Any = result.structured_content
    else:
        joined = "\n".join(texts)
        try:
            value = json.loads(joined) if joined.strip().startswith(("{", "[")) else joined
        except ValueError:
            value = joined
    return bool(result.is_error), value


def _jsonable(value: Any) -> dict[str, Any]:
    raw = json.loads(json.dumps(value, ensure_ascii=False, default=str))
    return raw if isinstance(raw, dict) else {"value": raw}


@dataclass(slots=True)
class Gateway:
    rt: Runtime
    federation: Federation = field(init=False)
    _core: dict[str, CoreTool] = field(init=False)

    def __post_init__(self) -> None:
        from resana_core.mcp.core_tools import CORE_TOOLS

        self.federation = Federation(self.rt.settings)
        self._core = {tool.spec.name: tool for tool in CORE_TOOLS}

    # ---- discovery -----------------------------------------------------------------------------

    async def _product_tools(
        self, session: AsyncSession, registry: Registry, principal: Principal, product: str
    ) -> list[RemoteTool]:
        entry = registry.products.get(product)
        url = str((entry.mcp if entry else {}).get("url") or "")
        if entry is None or not url:
            return []
        cached = self.federation.cached(product)
        if cached is not None:
            return cached
        token = await delegated_token(
            session,
            self.rt,
            subject=principal.subject(),
            product=product,
            run_id=principal.run_id,
            agent=principal.agent,
        )
        return await self.federation.list_tools(product, url, token)

    async def tools(self, principal: Principal) -> list[ToolSpec]:
        registry = await self.rt.registry()
        specs = [tool.spec for tool in self._core.values()]
        pending: list[tuple[str, str, str]] = []
        async with self.rt.sessionmaker() as session:
            for entry in registry.products.values():
                url = str(entry.mcp.get("url") or "")
                if not url or self.federation.down(entry.id):
                    continue
                if not principal.may_use_product(entry.id):
                    continue
                cached = self.federation.cached(entry.id)
                if cached is not None:
                    specs.extend(_remote_spec(registry, r) for r in cached)
                    continue
                try:
                    token = await delegated_token(
                        session,
                        self.rt,
                        subject=principal.subject(),
                        product=entry.id,
                        run_id=principal.run_id,
                        agent=principal.agent,
                    )
                except OAuthError as exc:
                    log.warning("mcp.exchange_failed", product=entry.id, error=exc.error)
                    continue
                pending.append((entry.id, url, token))
        fetched = await asyncio.gather(
            *(self.federation.list_tools(p, url, token) for p, url, token in pending),
            return_exceptions=True,
        )
        for remote in fetched:
            if isinstance(remote, BaseException):
                continue
            specs.extend(_remote_spec(registry, r) for r in remote)
        return [s for s in specs if principal.allows(s.name) and not principal.lacks_scope(s.name)]

    async def resolve(
        self, session: AsyncSession, principal: Principal, name: str
    ) -> ToolSpec | None:
        if name in self._core:
            return self._core[name].spec
        product, _, tool = name.partition(".")
        if not tool:
            return None
        registry = await self.rt.registry()
        try:
            remote = await self._product_tools(session, registry, principal, product)
        except ProductUnavailableError, OAuthError:
            return None
        match = next((r for r in remote if r.name == tool), None)
        return _remote_spec(registry, match) if match else None

    # ---- calls ---------------------------------------------------------------------------------

    async def call(
        self,
        principal: Principal,
        name: str,
        arguments: dict[str, Any] | None,
        *,
        call_id: str | None = None,
        step_seq: int = 0,
        reason: str | None = None,
    ) -> Outcome:
        with tracing.tool_span(tool=name, call_id=call_id, run_id=principal.run_id or None) as span:
            outcome = await self._call(principal, name, arguments, call_id, step_seq, reason)
            span.set_attributes(
                {"resana.tool_class": outcome.tool_class, "resana.outcome": outcome.status}
            )
            if outcome.failed:
                tracing.fail(span, outcome.message or outcome.status, outcome.status)
        product = name.split(".", 1)[0] if "." in name else "unknown"
        metrics.MCP_CALLS.labels(product, outcome.status).inc()
        if principal.run_id:
            metrics.AGENT_TOOL_CALLS.labels(outcome.tool_class, outcome.status).inc()
        return outcome

    async def _call(
        self,
        principal: Principal,
        name: str,
        arguments: dict[str, Any] | None,
        call_id: str | None,
        step_seq: int,
        reason: str | None,
    ) -> Outcome:
        args = dict(arguments or {})
        if not principal.allows(name):
            return Outcome("denied", name, "read", message=f"this agent may not use {name}")
        needed = principal.lacks_scope(name)
        if needed:
            return Outcome(
                "denied",
                name,
                "read",
                message=f"insufficient_scope: {name} needs a token with the scope {needed}",
                error="insufficient_scope",
                scope=needed,
            )
        async with self.rt.sessionmaker() as session:
            spec = await self.resolve(session, principal, name)
            if spec is None:
                return Outcome("error", name, "read", message=f"there is no tool named {name}")
            try:
                spec = self._classified(spec, args)
            except ProblemError as exc:
                return Outcome("error", name, spec.tool_class, message=exc.detail)
            prepared = await self._prepare(
                session, principal, spec, args, call_id, step_seq, reason
            )
            await session.commit()
        if isinstance(prepared, Outcome):
            return prepared
        row_id, run_args, approval_id, token = prepared
        return await self._execute(principal, spec, row_id, run_args, approval_id, token, reason)

    def _classified(self, spec: ToolSpec, args: dict[str, Any]) -> ToolSpec:
        """The spec with the class this call has, for a Core tool that decides it per call."""
        tool = self._core.get(spec.name)
        if tool is None or tool.classify is None:
            return spec
        tool_class = tool.classify(self.rt, args)
        return spec if tool_class == spec.tool_class else replace(spec, tool_class=tool_class)

    async def _prepare(
        self,
        session: AsyncSession,
        principal: Principal,
        spec: ToolSpec,
        args: dict[str, Any],
        call_id: str | None,
        step_seq: int,
        reason: str | None,
    ) -> Outcome | tuple[str, dict[str, Any], str | None, str | None]:
        if issue := identifiers.strange(spec.input_schema, args):
            return Outcome("error", spec.name, spec.tool_class, message=issue)
        settings = self.rt.settings
        key = f"{principal.run_id}:{call_id}" if principal.run_id and call_id else None
        row: AgentToolCall | None = None
        approved: Approval | None = None
        if key:
            row = await session.scalar(
                select(AgentToolCall).where(AgentToolCall.idempotency_key == key).with_for_update()
            )
        else:
            approved, row = await self._approved_direct(session, principal, spec.name, args)
        if row is not None:
            earlier = await self._earlier(session, spec, row)
            if earlier is not None:
                return earlier
            if row.status == "decided_approved":
                approved = approved or (
                    await session.get(Approval, row.approval_id) if row.approval_id else None
                )
                run_args = dict(approved.edited_payload or approved.payload) if approved else args
                if issue := identifiers.strange(spec.input_schema, run_args):
                    return Outcome("error", spec.name, spec.tool_class, message=issue)
                row.status = "running"
                row.started_at = datetime.now(UTC)
                if approved is not None and spec.product != "core":
                    # a product that checks /policies/check again before acting is let through
                    # once; the grant lives no longer than the delegated token
                    await policy.grant(
                        session,
                        org_id=principal.org_id,
                        user_id=principal.user_id,
                        agent=principal.agent,
                        action=spec.name,
                        approval_id=approved.id,
                        run_id=principal.run_id,
                        ttl=timedelta(seconds=settings.mcp_delegated_token_ttl),
                    )
                token = await self._token(session, principal, spec)
                return row.id, run_args, approved.id if approved else None, token
        decision = await policy.check(
            session,
            settings,
            org_id=principal.org_id,
            subject=principal.user_id,
            agent=principal.agent,
            action=spec.name,
            tool_class=spec.tool_class,
            default_autonomy=principal.default_autonomy,
            ceiling=principal.autonomy,
            use_grants=False,
        )
        now = datetime.now(UTC)
        if row is None:
            row = AgentToolCall(
                id=new_id("tc"),
                run_id=principal.run_id or "",
                org_id=principal.org_id,
                step_seq=step_seq,
                call_id=(call_id or "")[:120],
                tool=spec.name,
                tool_class=spec.tool_class,
                arguments=args,
                status="new",
                idempotency_key="",
                created_at=now,
            )
            row.idempotency_key = key or f"direct:{row.id}"
            session.add(row)
        row.decision = decision.decision
        row.reason = decision.reason
        if decision.decision == "deny":
            row.status = "denied"
            row.finished_at = now
            return Outcome(
                "denied", spec.name, spec.tool_class, message=decision.reason, tool_call_id=row.id
            )
        if decision.decision == "approval":
            approval = await self._ask(session, principal, spec, row, args, reason)
            row.status = "pending_approval"
            row.approval_id = approval.id
            return Outcome(
                "pending_approval",
                spec.name,
                spec.tool_class,
                message=f"{decision.reason}; a person has been asked to approve it",
                approval_id=approval.id,
                tool_call_id=row.id,
            )
        row.status = "running"
        row.started_at = now
        await session.flush()
        token = await self._token(session, principal, spec)
        return row.id, args, None, token

    async def _earlier(
        self, session: AsyncSession, spec: ToolSpec, row: AgentToolCall
    ) -> Outcome | None:
        """What an earlier attempt of the same call already settled, if anything."""
        if row.status == DONE:
            return Outcome(
                "ok",
                spec.name,
                spec.tool_class,
                result=row.result.get("value"),
                approval_id=row.approval_id,
                tool_call_id=row.id,
            )
        if row.status == "failed":
            return Outcome(
                "error", spec.name, spec.tool_class, message=row.error, tool_call_id=row.id
            )
        if row.status == "denied":
            return Outcome(
                "denied", spec.name, spec.tool_class, message=row.reason, tool_call_id=row.id
            )
        if row.status == "pending_approval":
            return Outcome(
                "pending_approval",
                spec.name,
                spec.tool_class,
                message="still waiting for a person to decide",
                approval_id=row.approval_id,
                tool_call_id=row.id,
            )
        if row.status.startswith("decided_") and row.status != "decided_approved":
            approval = await session.get(Approval, row.approval_id) if row.approval_id else None
            verdict = row.status.removeprefix("decided_")
            note = f": {approval.note}" if approval and approval.note else ""
            return Outcome(
                "rejected",
                spec.name,
                spec.tool_class,
                message=VERDICTS.get(verdict, f"the action was not approved ({verdict})") + note,
                approval_id=row.approval_id,
                tool_call_id=row.id,
            )
        if row.status == "running" and spec.tool_class != "read":
            # its worker died mid-call: the product may have acted, so it is never sent again
            row.status = INTERRUPTED
            row.error = (
                "an earlier attempt of this call was interrupted and may have run; "
                "check its effect before trying again"
            )
            row.finished_at = datetime.now(UTC)
        if row.status == INTERRUPTED:
            return Outcome(
                "error", spec.name, spec.tool_class, message=row.error, tool_call_id=row.id
            )
        return None

    async def _approved_direct(
        self, session: AsyncSession, principal: Principal, name: str, args: dict[str, Any]
    ) -> tuple[Approval | None, AgentToolCall | None]:
        """Outside a run, an approved call runs when it is asked for again with the arguments
        that were proposed."""
        rows = (
            await session.scalars(
                select(Approval)
                .where(
                    Approval.org_id == principal.org_id,
                    Approval.on_behalf_of == principal.user_id,
                    Approval.agent == principal.agent,
                    Approval.action == name,
                    Approval.run_id.is_(None),
                    Approval.tool_call_id.is_not(None),
                    Approval.status.in_(("pending", "approved")),
                    Approval.outcome.is_(None),
                )
                .order_by(Approval.created_at)
                .limit(50)
            )
        ).all()
        for approval in rows:
            if approval.payload != args or approval.tool_call_id is None:
                continue
            row = await session.get(AgentToolCall, approval.tool_call_id, with_for_update=True)
            if row is not None and row.status in ("pending_approval", "decided_approved"):
                return approval, row
        return None, None

    async def _token(
        self, session: AsyncSession, principal: Principal, spec: ToolSpec
    ) -> str | None:
        if spec.product == "core":
            return None
        return await delegated_token(
            session,
            self.rt,
            subject=principal.subject(),
            product=spec.product,
            run_id=principal.run_id,
            agent=principal.agent,
        )

    async def _ask(
        self,
        session: AsyncSession,
        principal: Principal,
        spec: ToolSpec,
        row: AgentToolCall,
        args: dict[str, Any],
        reason: str | None,
    ) -> Approval:
        settings = self.rt.settings
        definitions = self.rt.ai.definitions.all(await self.rt.registry())
        known = definitions.get(principal.agent)
        titles = {}
        for locale in ("en", "fa"):
            t = Translator(locale)
            agent_name = (known.name.get(locale) or known.name.get("en")) if known else None
            titles[locale] = t(
                "agents.approval_title",
                agent=agent_name or principal.agent,
                tool=spec.title or spec.name,
            )
        properties = (spec.input_schema or {}).get("properties") or {}
        request = ApprovalRequest(
            org_id=principal.org_id,
            product="core",
            action=spec.name,
            tool=spec.tool,
            tool_class=spec.tool_class,
            agent=principal.agent,
            subject=f"user:{principal.user_id}",
            kind="tool_call",
            title=titles["en"],
            summary=(reason or "")[:2000] or None,
            summary_i18n=titles,
            payload=args,
            # the person may change what the agent proposed, not add what it left out
            editable=sorted(str(k) for k in properties if k in args),
            idempotency_key=f"tool:{row.idempotency_key}"[:200],
            requested_by=principal.agent,
            run_id=principal.run_id,
            tool_call_id=row.id,
        )
        approval, created = await approvals.create(session, settings, request)
        if created:
            await approvals.notify_deciders(session, self.rt, approval)
        return approval

    async def _execute(
        self,
        principal: Principal,
        spec: ToolSpec,
        row_id: str,
        args: dict[str, Any],
        approval_id: str | None,
        token: str | None,
        reason: str | None,
    ) -> Outcome:
        ok = True
        value: Any = None
        message: str | None = None
        async with self.rt.sessionmaker() as session:
            if spec.product == "core":
                tool = self._core[spec.name]
                ctx = ToolContext(session, self.rt, principal, self)
                try:
                    if tool.transactional:
                        async with session.begin_nested():
                            value = await tool.handler(ctx, args)
                    else:
                        value = await tool.handler(ctx, args)
                except ProblemError as exc:
                    ok, message = False, exc.detail
                except (ValueError, KeyError, TypeError) as exc:
                    ok, message = False, f"invalid arguments: {exc}"
            else:
                registry = await self.rt.registry()
                url = str(registry.products[spec.product].mcp.get("url") or "")
                try:
                    is_error, value = _result_of(
                        await self.federation.call_tool(
                            spec.product, url, token or "", spec.tool, args
                        )
                    )
                except ProductUnavailableError as exc:
                    ok, message = False, str(exc)
                else:
                    if is_error:
                        ok, message = False, value if isinstance(value, str) else None
            await self._settle(
                session, principal, spec, row_id, args, approval_id, ok, value, message, reason
            )
            await session.commit()
        status = "ok" if ok else "error"
        return Outcome(
            status,
            spec.name,
            spec.tool_class,
            result=value if ok or value else None,
            message=message,
            approval_id=approval_id,
            tool_call_id=row_id,
        )

    async def _settle(
        self,
        session: AsyncSession,
        principal: Principal,
        spec: ToolSpec,
        row_id: str,
        args: dict[str, Any],
        approval_id: str | None,
        ok: bool,
        value: Any,
        message: str | None,
        reason: str | None,
    ) -> None:
        now = datetime.now(UTC)
        row = await session.get(AgentToolCall, row_id, with_for_update=True)
        if row is not None:
            row.status = DONE if ok else "failed"
            row.result = {"value": _jsonable(value)} if ok else {}
            row.error = None if ok else (message or "the tool failed")[:2000]
            row.finished_at = now
        if approval_id:
            approval = await session.get(Approval, approval_id, with_for_update=True)
            if approval is not None and approval.outcome is None:
                approval.outcome = DONE if ok else "failed"
                approval.outcome_at = now
            await session.execute(delete(PolicyGrant).where(PolicyGrant.approval_id == approval_id))
        if ok and spec.tool_class != "read":
            await service.record(
                session,
                org_id=principal.org_id,
                product=spec.product,
                action=spec.name,
                tool_class=spec.tool_class,
                agent=principal.agent,
                run_id=principal.run_id,
                on_behalf_of=principal.user_id,
                reason=reason,
                tool_input=args,
                tool_output=value,
                approval_id=approval_id,
                source="gateway",
            )
