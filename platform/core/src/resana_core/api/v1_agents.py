"""Agents: approvals, policy checks, runs (with an SSE step stream), ledger, memory and autonomy.

Products' own agents (Ahanroba, Niroo, Fori, Moaref, Pazira) call these with service tokens:
``/policies/check`` before acting, ``/approvals`` when a person must decide, ``/agents/runs`` and
``/agents/ledger`` to register what they did. People use their own tokens to see and decide
approvals, follow runs, read the ledger and their agents' memory, and set autonomy.
"""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.agents import approvals, policy, service
from resana_core.agents.approvals import ApprovalRequest
from resana_core.agents.definitions import AgentDefinition
from resana_core.deps import Authed, Caller, Db, IdemHeader, OrgHint, Rt, ServiceCaller, org_scope
from resana_core.errors import ProblemError, forbidden, invalid, not_found
from resana_core.models import AgentRun, Approval, AutonomyProfile, LedgerEntry, Membership
from resana_core.registry import Registry
from resana_core.runtime import Runtime

router = APIRouter(prefix="/platform/v1", tags=["agents"])

MANAGERS = ("owner", "admin")


# ---- request bodies -------------------------------------------------------------------------------


class ApprovalIn(BaseModel):
    """The union of every product's approval request."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    org_id: str | None = None
    tenant: str | None = None
    product: str | None = None
    agent: str | None = None
    action: str | None = None
    tool: str | None = None
    tool_class: str | None = None
    action_class: str | None = Field(default=None, alias="class")  # Niroo
    kind: str = "generic"
    subject: str | None = None
    subject_ref: str | None = None  # Ahanroba
    on_behalf_of: str | None = None
    title: str | None = None
    summary: str | dict[str, str] | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    editable: list[str] = Field(default_factory=list)
    approver_ids: list[str] = Field(default_factory=list)
    approver_role: str | None = None
    required_role: str | None = None
    review_url: str | None = None
    callback_ref: str | None = None
    idempotency_key: str | None = None
    requested_by: str | None = None
    run_id: str | None = None
    expires_at: datetime | None = None


class DecisionIn(BaseModel):
    decision: str
    payload: dict[str, Any] | None = None
    edits: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=4000)
    on_behalf_of: str | None = None  # products deciding for a person they verified (bot buttons)
    decided_by: str | None = None


class OutcomeIn(BaseModel):
    status: str
    result: dict[str, Any] | None = None


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    agent: str
    subject: str | None = None
    on_behalf_of: str | None = None
    action: str | None = None
    product: str | None = None
    tool: str | None = None
    tool_class: str | None = None
    action_class: str | None = Field(default=None, alias="class")  # Niroo
    profile: str | None = None  # the autonomy the product's own settings give its agent (Niroo)
    org_id: str | None = None
    tenant: str | None = None


class RunIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent: str | None = None  # Ahanroba names the kind instead: <product>.<kind>
    kind: str | None = None
    subject_ref: str | None = None
    requested_by: str | None = None
    input: dict[str, Any] = Field(default_factory=dict)
    inputs: dict[str, Any] | None = None  # a playbook's inputs ({name} in its prompt and steps)
    message: str | None = Field(default=None, max_length=20_000)
    goal: str | None = Field(default=None, max_length=20_000)
    playbook: str | None = None
    title: str | None = None
    autonomy: str | None = None
    budget: dict[str, Any] | None = None
    subject: str | None = None
    on_behalf_of: str | None = None
    status: str | None = None
    org_id: str | None = None
    tenant: str | None = None
    idempotency_key: str | None = None
    locale: str | None = None


class RunPatchIn(BaseModel):
    status: str | None = None
    output: dict[str, Any] | None = None
    error: str | None = None
    usage: dict[str, Any] | None = None
    title: str | None = None
    reason: str | None = None


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)


class LedgerIn(BaseModel):
    """One entry, or ``entries`` (Ahanroba sends its mission ledger in batches)."""

    model_config = ConfigDict(extra="allow")

    entries: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    agent: str | None = None
    action: str | None = None
    tool_class: str | None = None
    run_id: str | None = None
    subject: str | None = None
    on_behalf_of: str | None = None
    reason: str | None = None
    input: Any = None
    output: Any = None
    approval_id: str | None = None
    cost: dict[str, Any] | None = None
    org_id: str | None = None
    tenant: str | None = None


class MemoryIn(BaseModel):
    agent: str
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=4000)
    subject: str | None = None
    scope: str = "me"
    org_id: str | None = None
    tenant: str | None = None


class AutonomyIn(BaseModel):
    mode: str
    caps: dict[str, int] = Field(default_factory=dict)
    scope: str = "me"


# ---- helpers --------------------------------------------------------------------------------------


async def _org(session: AsyncSession, who: Caller, hint: str | None, *body: str | None) -> str:
    return await org_scope(session, who, hint or next((b for b in body if b), None))


async def _role(session: AsyncSession, org_id: str, user_id: str) -> str | None:
    return await session.scalar(
        select(Membership.role).where(Membership.org_id == org_id, Membership.user_id == user_id)
    )


async def _member(session: AsyncSession, org_id: str, user_id: str) -> str:
    role = await _role(session, org_id, user_id)
    if role is None:
        raise invalid("that person is not a member of the organization")
    return role


def owns_agent(product: str | None, agent: str) -> bool:
    """A product's agents are named ``<product>`` or ``<product>.<name>``."""
    return bool(product) and (agent == product or agent.startswith(f"{product}."))


def qualify(registry: Registry, product: str, raw: str) -> str:
    """``publish`` or ``ai.mission_planner`` from Ahanroba is ``ahanroba.<raw>``; a name that
    starts with a registered product (or ``core``) is already namespaced."""
    head = raw.split(".", 1)[0]
    return (
        raw if "." in raw and (head in registry.products or head == "core") else f"{product}.{raw}"
    )


def split_action(action: str | None, product: str | None, tool: str | None) -> tuple[str, str]:
    """``fori.publish_opening`` or ``product`` + ``tool`` → (product, tool)."""
    if action and "." in action:
        head, _, rest = action.partition(".")
        return head, rest
    if product and (tool or action):
        return product, str(tool or action)
    raise invalid("name the action as <product>.<tool>")


def tool_class_for(registry: Registry, product: str, tool: str, asked: str | None) -> str:
    entry = registry.products.get(product)
    declared = entry.tools.get(tool) if entry is not None else None
    return policy.stricter(declared, asked) if (declared or asked) else "write"


async def _definition(rt: Runtime, agent: str, product: str) -> AgentDefinition:
    registry = await rt.registry()
    return rt.ai.definitions.for_product_agent(registry, agent, product)


# ---- approvals ------------------------------------------------------------------------------------


@router.post("/approvals", response_model=None)
async def request_approval(
    body: ApprovalIn, who: Authed, session: Db, rt: Rt, org: OrgHint, key: IdemHeader = None
) -> JSONResponse:
    org_id = await _org(session, who, org, body.org_id, body.tenant)
    product = who.product or "core"
    if body.product and body.product != product and who.kind == "service":
        raise forbidden("a product can only ask for approvals of its own actions")
    raw = body.action or body.tool or body.kind
    registry = await rt.registry()
    owner, tool = split_action(qualify(registry, product, raw), None, None)
    if who.kind == "service" and owner != product:
        raise forbidden("a product can only ask for approvals of its own actions")
    tool_class = tool_class_for(registry, owner, tool, body.tool_class or body.action_class)
    if body.run_id:
        # the caller's own run in this org: deciding the approval resumes that run
        await _visible_run(session, who, body.run_id, org=org_id)
    subject = body.subject or (f"user:{body.on_behalf_of}" if body.on_behalf_of else None)
    if who.kind != "service" and who.user is not None:
        subject = subject or f"user:{who.user.id}"
    summary = body.summary
    request = ApprovalRequest(
        org_id=org_id,
        product=product,
        action=f"{owner}.{tool}",
        tool=tool,
        tool_class=tool_class,
        agent=body.agent or (str(who.claims.get("agent_id")) if who.kind == "agent" else None),
        subject=subject,
        subject_ref=body.subject_ref,
        kind=body.kind,
        title=body.title,
        summary=summary if isinstance(summary, str) else None,
        summary_i18n=summary if isinstance(summary, dict) else None,
        payload=body.payload,
        editable=body.editable,
        approver_ids=body.approver_ids,
        approver_role=body.approver_role or body.required_role,
        review_url=body.review_url,
        callback_ref=body.callback_ref,
        idempotency_key=key or body.idempotency_key,
        requested_by=who.client_id if who.kind == "service" else who.sub,
        requester_user_id=body.requested_by,
        run_id=body.run_id,
        expires_at=body.expires_at,
    )
    approval, created = await approvals.create(session, rt.settings, request)
    if created:
        await approvals.notify_deciders(session, rt, approval)
    out = approvals.view(approval)
    return JSONResponse(out, status_code=201 if created else 200)


@router.get("/approvals")
async def list_approvals(
    who: Authed,
    session: Db,
    org: OrgHint,
    status: str | None = None,
    product: str | None = None,
    subject: str | None = None,
    agent: str | None = None,
    run_id: str | None = None,
    org_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    org_id = await _org(session, who, org, org_id)
    query = select(Approval).where(Approval.org_id == org_id)
    if who.kind == "service":
        query = query.where(Approval.product == (who.product or "core"))
    elif product:
        query = query.where(Approval.product == product)
    if status:
        query = query.where(Approval.status == status)
    if subject:
        query = query.where(Approval.on_behalf_of == policy.subject_user(subject))
    if agent:
        query = query.where(Approval.agent == agent)
    if run_id:
        query = query.where(Approval.run_id == run_id)
    rows = list(
        (await session.scalars(query.order_by(Approval.created_at.desc()).limit(500))).all()
    )
    if who.kind == "service":
        items = [approvals.view(a) for a in rows[:limit]]
        return {"items": items, "data": items}
    role = await _role(session, org_id, who.sub)
    rows = [
        a
        for a in rows
        if approvals.may_decide(a, who.sub, role)
        or a.on_behalf_of == who.sub
        or a.requester_user_id == who.sub
    ][:limit]
    items = []
    for row in rows:
        item = approvals.view(row)
        item["can_decide"] = (
            row.status == "pending"
            and approvals.may_decide(row, who.sub, role)
            and row.requester_user_id != who.sub
        )
        items.append(item)
    return {"items": items, "data": items}


async def _installed(session: AsyncSession, who: Caller, org_id: str, what: str) -> None:
    """A product's service token reaches a record only in an org that installed it (404)."""
    try:
        await org_scope(session, who, org_id)
    except ProblemError as exc:
        raise not_found(what) from exc


async def _visible_approval(
    session: AsyncSession, who: Caller, approval_id: str, org: str | None = None
) -> Approval:
    approval = await approvals.get(session, approval_id)
    if org and approval.org_id != org:
        raise not_found("approval")
    if who.kind == "service":
        if approval.product != (who.product or "core"):
            raise not_found("approval")
        await _installed(session, who, approval.org_id, "approval")
        return approval
    role = await _role(session, approval.org_id, who.sub)
    if role is None:
        raise not_found("approval")
    if not (
        approvals.may_decide(approval, who.sub, role)
        or approval.on_behalf_of == who.sub
        or approval.requester_user_id == who.sub
    ):
        raise not_found("approval")
    return approval


@router.get("/approvals/{approval_id}")
async def get_approval(approval_id: str, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    return approvals.view(await _visible_approval(session, who, approval_id, org))


@router.post("/approvals/{approval_id}/decision")
async def decide_approval(
    approval_id: str, body: DecisionIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    if who.kind == "service":
        await _visible_approval(session, who, approval_id, org)
        person = policy.subject_user(body.on_behalf_of or body.decided_by)
        if not person:
            raise invalid("name the person who decided (on_behalf_of: usr_…)")
        via = f"product:{who.product}"
    elif who.kind == "agent":
        raise forbidden("agents cannot decide approvals")
    else:
        person = who.sub
        via = "api"
    approval = await approvals.decide(
        session,
        rt.settings,
        approval_id=approval_id,
        user_id=person,
        decision=body.decision,
        edits=body.edits if body.edits is not None else _edits(body.payload),
        note=body.note,
        via=via,
    )
    return approvals.view(approval)


def _edits(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    return payload or None


@router.put("/approvals/{approval_id}/outcome")
@router.post("/approvals/{approval_id}/outcome")
async def approval_outcome(
    approval_id: str, body: OutcomeIn, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    await _visible_approval(session, who, approval_id, org)
    approval = await approvals.record_outcome(
        session,
        approval_id=approval_id,
        product=who.product or "core",
        status=body.status,
        result=body.result,
    )
    return approvals.view(approval)


# ---- policy ---------------------------------------------------------------------------------------


@router.post("/policies/check")
async def check_policy(
    body: PolicyIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await _org(session, who, org, body.org_id, body.tenant)
    registry = await rt.registry()
    owner = body.product or who.product
    action = qualify(registry, owner, body.action) if body.action and owner else body.action
    product, tool = split_action(action, owner, body.tool)
    if who.kind == "service" and who.product and product != who.product:
        raise forbidden("a product can only check its own actions")
    definition = rt.ai.definitions.get(registry, body.agent)
    decision = await policy.check(
        session,
        rt.settings,
        org_id=org_id,
        subject=body.subject or body.on_behalf_of,
        agent=body.agent,
        action=f"{product}.{tool}",
        tool_class=tool_class_for(registry, product, tool, body.tool_class or body.action_class),
        default_autonomy=(body.profile if body.profile in policy.AUTONOMY_MODES else None)
        or (definition.autonomy if definition else None),
    )
    return decision.public()


# ---- runs -----------------------------------------------------------------------------------------


@router.get("/agents/definitions")
async def list_definitions(who: Authed, rt: Rt, locale: str = "en") -> dict[str, Any]:
    registry = await rt.registry()
    items = [d.public(locale) for d in rt.ai.definitions.all(registry).values()]
    return {"items": sorted(items, key=lambda d: d["id"])}


@router.post("/agents/runs", response_model=None)
async def start_run(
    body: RunIn, who: Authed, session: Db, rt: Rt, org: OrgHint, key: IdemHeader = None
) -> JSONResponse:
    org_id = await _org(session, who, org, body.org_id, body.tenant)
    registry = await rt.registry()
    product = who.product or "core"
    agent = body.agent or (f"{product}.{body.kind}" if body.kind else product)
    definition = rt.ai.definitions.get(registry, agent)
    if who.kind == "service":
        if definition is None or definition.executor == "product":
            definition = rt.ai.definitions.for_product_agent(registry, agent, product)
            if not owns_agent(product, definition.id):
                raise forbidden("a product registers runs of its own agents")
        person = policy.subject_user(body.on_behalf_of or body.subject or body.requested_by)
        if person:
            await _member(session, org_id, person)
        elif definition.executor == "core":
            raise invalid("a Core agent acts for a person: name on_behalf_of")
        requested_by = who.client_id
    else:
        if definition is None:
            raise not_found("agent")
        if definition.executor != "core":
            raise invalid("this agent runs in its product; start it there")
        person = who.sub
        requested_by = who.sub
    run_input = dict(body.input)
    for field_name in ("message", "goal", "playbook", "locale"):
        value = getattr(body, field_name)
        if value:
            run_input[field_name] = value
    if body.inputs:
        run_input["inputs"] = dict(body.inputs)
    if body.playbook and definition.playbook(body.playbook) is None:
        raise invalid("unknown playbook", field="playbook")
    run, created = await service.create_run(
        session,
        rt.settings,
        org_id=org_id,
        definition=definition,
        run_input=run_input,
        title=body.title,
        requested_by=requested_by,
        on_behalf_of=person or None,
        autonomy=body.autonomy,
        budget=body.budget,
        scopes=sorted(who.scopes),
        idempotency_key=key or body.idempotency_key,
        product=definition.product if definition.executor == "core" else product,
        status=body.status,
        subject=body.subject_ref or body.subject,
        kind=body.kind,
    )
    return JSONResponse(service.run_view(run), status_code=201 if created else 200)


async def _visible_run(
    session: AsyncSession, who: Caller, run_id: str, *, lock: bool = False, org: str | None = None
) -> AgentRun:
    run = await service.get_run(session, run_id, lock=lock)
    if org and run.org_id != org:
        raise not_found("run")
    if who.kind == "service":
        if run.product != who.product and run.requested_by != who.client_id:
            raise not_found("run")
        await _installed(session, who, run.org_id, "run")
        return run
    role = await _role(session, run.org_id, who.sub)
    if role is None:
        raise not_found("run")
    if role not in MANAGERS and who.sub not in (run.on_behalf_of, run.requested_by):
        raise not_found("run")
    return run


@router.get("/agents/runs")
async def list_runs(
    who: Authed,
    session: Db,
    org: OrgHint,
    status: str | None = None,
    agent: str | None = None,
    org_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    org_id = await _org(session, who, org, org_id)
    query = select(AgentRun).where(AgentRun.org_id == org_id)
    if who.kind == "service":
        query = query.where(
            or_(AgentRun.product == who.product, AgentRun.requested_by == who.client_id)
        )
    elif await _role(session, org_id, who.sub) not in MANAGERS:
        query = query.where(or_(AgentRun.on_behalf_of == who.sub, AgentRun.requested_by == who.sub))
    if status:
        query = query.where(AgentRun.status == status)
    if agent:
        query = query.where(AgentRun.agent == agent)
    rows = (await session.scalars(query.order_by(AgentRun.created_at.desc()).limit(limit))).all()
    items = [service.run_view(r) for r in rows]
    return {"items": items, "data": items}


@router.get("/agents/runs/{run_id}")
async def get_run(
    run_id: str, who: Authed, session: Db, org: OrgHint, steps: bool = True
) -> dict[str, Any]:
    run = await _visible_run(session, who, run_id, org=org)
    out = service.run_view(run, approvals=await service.pending_approvals(session, run.id))
    if steps:
        out["step_list"] = [
            service.step_view(s) for s in await service.steps_after(session, run.id, 0)
        ]
    return out


@router.patch("/agents/runs/{run_id}")
async def update_run(
    run_id: str, body: RunPatchIn, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    run = await _visible_run(session, who, run_id, lock=True, org=org)
    await service.update_product_run(
        session,
        run,
        status=body.status,
        output=body.output,
        error=body.error,
        usage=body.usage,
        title=body.title,
        reason=body.reason,
    )
    return service.run_view(run)


@router.post("/agents/runs/{run_id}/cancel")
async def cancel_run(run_id: str, who: Authed, session: Db, rt: Rt, org: OrgHint) -> dict[str, Any]:
    run = await _visible_run(session, who, run_id, lock=True, org=org)
    await service.cancel(session, rt.settings, run)
    return service.run_view(run)


@router.post("/agents/runs/{run_id}/messages", status_code=201)
async def post_message(
    run_id: str, body: MessageIn, who: Authed, session: Db, org: OrgHint
) -> dict[str, Any]:
    run = await _visible_run(session, who, run_id, lock=True, org=org)
    step = await service.post_message(session, run, body.content, author=who.sub)
    return {"run": service.run_view(run), "step": service.step_view(step)}


@router.get("/agents/runs/{run_id}/steps")
async def list_steps(
    run_id: str, who: Authed, session: Db, org: OrgHint, after: Annotated[int, Query(ge=0)] = 0
) -> dict[str, Any]:
    run = await _visible_run(session, who, run_id, org=org)
    items = [service.step_view(s) for s in await service.steps_after(session, run.id, after)]
    return {"items": items, "status": run.status}


@router.get("/agents/runs/{run_id}/stream", response_model=None)
async def stream_run(
    run_id: str,
    request: Request,
    who: Authed,
    session: Db,
    rt: Rt,
    org: OrgHint,
    after: int = 0,
) -> StreamingResponse:
    """Server-sent events: one ``step`` event per step (id = seq), then ``end`` when the run is
    finished or waits for a person. ``Last-Event-ID`` resumes after a reconnect."""
    run = await _visible_run(session, who, run_id, org=org)
    last = request.headers.get("last-event-id")
    start = int(last) if last and last.isdigit() else after
    await session.commit()
    return StreamingResponse(
        _steps(rt, run.id, start),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _steps(rt: Runtime, run_id: str, after: int) -> AsyncIterator[bytes]:
    notifier = rt.ai.notifier
    wake = notifier.watch(run_id)
    idle_since = datetime.now(UTC)
    try:
        while True:
            wake.clear()
            async with rt.sessionmaker() as session:
                steps = await service.steps_after(session, run_id, after)
                run = await session.get(AgentRun, run_id)
            for step in steps:
                after = step.seq
                data = json.dumps(service.step_view(step), ensure_ascii=False)
                yield f"id: {step.seq}\nevent: step\ndata: {data}\n\n".encode()
            if run is None or run.status in (
                "succeeded",
                "failed",
                "cancelled",
                "budget_exhausted",
                "awaiting_approval",
            ):
                if not steps:
                    status = run.status if run else "gone"
                    yield f"event: end\ndata: {json.dumps({'status': status})}\n\n".encode()
                    return
                continue
            if steps:
                idle_since = datetime.now(UTC)
            elif (datetime.now(UTC) - idle_since).total_seconds() > 15:
                yield b": keep-alive\n\n"
                idle_since = datetime.now(UTC)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=rt.settings.agents_poll_seconds)
    finally:
        notifier.unwatch(run_id, wake)


# ---- ledger ---------------------------------------------------------------------------------------


@router.get("/agents/ledger")
async def list_ledger(
    who: Authed,
    session: Db,
    org: OrgHint,
    run_id: str | None = None,
    agent: str | None = None,
    org_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    org_id = await _org(session, who, org, org_id)
    query = select(LedgerEntry).where(LedgerEntry.org_id == org_id)
    if who.kind == "service":
        query = query.where(LedgerEntry.product == who.product)
    elif await _role(session, org_id, who.sub) not in MANAGERS:
        query = query.where(LedgerEntry.on_behalf_of == who.sub)
    if run_id:
        query = query.where(LedgerEntry.run_id == run_id)
    if agent:
        query = query.where(LedgerEntry.agent == agent)
    rows = (await session.scalars(query.order_by(LedgerEntry.at.desc()).limit(limit))).all()
    items = [service.ledger_view(e) for e in rows]
    return {"items": items, "data": items}


def _ledger_item(raw: dict[str, Any]) -> dict[str, Any]:
    """The fields of one entry in any product's shape."""
    cost = raw.get("cost")
    at = raw.get("at")
    when: datetime | None = None
    if isinstance(at, str):
        with contextlib.suppress(ValueError):
            when = datetime.fromisoformat(at)
    detail = raw.get("input") if raw.get("input") is not None else raw.get("detail")
    return {
        "action": str(raw.get("action") or ""),
        "tool_class": raw.get("tool_class") or raw.get("class") or raw.get("action_class"),
        "agent": raw.get("agent"),
        "run_id": raw.get("run_id") or raw.get("run_ref"),
        "person": raw.get("on_behalf_of") or raw.get("subject"),
        "reason": raw.get("reason") or raw.get("step"),
        "input": detail if detail is not None else {},
        "output": raw.get("output") if raw.get("output") is not None else {},
        "approval_id": raw.get("approval_id"),
        "cost": cost if isinstance(cost, dict) else ({"value": cost} if cost is not None else None),
        "subject_ref": raw.get("subject_ref"),
        "at": when,
    }


@router.post("/agents/ledger", status_code=201)
async def add_ledger(
    body: LedgerIn, who: ServiceCaller, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await _org(session, who, org, body.org_id, body.tenant)
    product = who.product or "core"
    raws = body.entries if body.entries is not None else [body.model_dump(exclude={"entries"})]
    registry = await rt.registry()
    views = []
    for raw in raws:
        item = _ledger_item({**(body.model_extra or {}), **raw})
        if not item["action"]:
            raise invalid("every ledger entry names its action")
        action = qualify(registry, product, item["action"])
        if not action.startswith(f"{product}."):
            raise forbidden("a product records its own actions")
        _, tool = split_action(action, product, None)
        entry = await service.record(
            session,
            org_id=org_id,
            product=product,
            action=action,
            tool_class=tool_class_for(registry, product, tool, item["tool_class"]),
            agent=item["agent"] or product,
            run_id=item["run_id"],
            on_behalf_of=policy.subject_user(item["person"]) or None,
            reason=item["reason"],
            tool_input=item["input"],
            tool_output=item["output"],
            approval_id=item["approval_id"],
            cost=item["cost"],
            source=product,
            subject_ref=item["subject_ref"],
            at=item["at"],
        )
        views.append(service.ledger_view(entry))
    if body.entries is None:
        return views[0]
    return {"items": views, "count": len(views)}


# ---- memory ---------------------------------------------------------------------------------------


@router.get("/agents/memory")
async def list_memory(
    who: Authed,
    session: Db,
    org: OrgHint,
    agent: str | None = None,
    q: str | None = None,
    subject: str | None = None,
    org_id: str | None = None,
    tenant: str | None = None,
) -> dict[str, Any]:
    org_id = await _org(session, who, org, org_id, tenant)
    # a product reads its agents' memory of a person, or of the whole organization
    user_id = policy.subject_user(subject) if who.kind == "service" else who.sub
    rows = await service.recall(session, org_id=org_id, user_id=user_id, agent=agent, query=q)
    if who.kind == "service":
        rows = [r for r in rows if owns_agent(who.product, r.agent)]
    items = [service.memory_view(m) for m in rows]
    return {"items": items, "data": items}


@router.put("/agents/memory", status_code=201)
@router.post("/agents/memory", status_code=201)
async def add_memory(
    body: MemoryIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await _org(session, who, org, body.org_id, body.tenant)
    if who.kind == "service":
        if not owns_agent(who.product, body.agent):
            raise forbidden("a product writes the memory of its own agents")
        # about one person (subject), else what the agent knows about the whole organization
        user_id = policy.subject_user(body.subject)
        if user_id:
            await _member(session, org_id, user_id)
    else:
        user_id = who.sub
        if body.scope == "org":
            if await _role(session, org_id, who.sub) not in MANAGERS:
                raise forbidden("only owners and admins set what agents remember for everyone")
            user_id = ""
    item = await service.remember(
        session,
        rt.settings,
        org_id=org_id,
        user_id=user_id,
        agent=body.agent,
        key=body.key,
        value=body.value,
        source=who.client_id or who.sub,
    )
    return service.memory_view(item)


@router.delete("/agents/memory/{item_id}", status_code=204)
async def delete_memory(item_id: str, who: Authed, session: Db, org: OrgHint) -> None:
    from resana_core.models import MemoryItem

    item = await session.get(MemoryItem, item_id)
    if item is None or (org and item.org_id != org):
        raise not_found("memory")
    if who.kind == "service":
        # a product forgets what its agents knew about an organization; people delete the rest
        if not owns_agent(who.product, item.agent) or item.user_id:
            raise not_found("memory")
        await _installed(session, who, item.org_id, "memory")
        await session.delete(item)
        return
    role = await _role(session, item.org_id, who.sub)
    if role is None:
        raise not_found("memory")
    await service.forget(
        session, org_id=item.org_id, user_id=who.sub, item_id=item_id, manager=role in MANAGERS
    )


# ---- autonomy -------------------------------------------------------------------------------------


@router.get("/agents/autonomy-profiles")
async def list_profiles(
    who: Authed, session: Db, rt: Rt, org: OrgHint, org_id: str | None = None
) -> dict[str, Any]:
    org_id = await _org(session, who, org, org_id)
    users = [""] if who.kind == "service" else ["", who.sub]
    rows = (
        await session.scalars(
            select(AutonomyProfile).where(
                AutonomyProfile.org_id == org_id, AutonomyProfile.user_id.in_(users)
            )
        )
    ).all()
    items = [service.profile_view(p) for p in rows]
    return {
        "items": items,
        "default": {
            "mode": rt.settings.agents_default_autonomy,
            "caps": policy.default_caps(rt.settings),
        },
        "modes": list(policy.AUTONOMY_MODES),
    }


@router.put("/agents/autonomy-profiles/{agent}")
async def set_profile(
    agent: str, body: AutonomyIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    """Only a person, signed in recently (step-up), changes how freely agents act."""
    if who.kind != "user" or who.user is None:
        raise forbidden("only a person can change agent autonomy")
    auth_time = int(who.claims.get("auth_time") or 0)
    age = datetime.now(UTC).timestamp() - auth_time
    if age > rt.settings.agents_step_up_seconds:
        raise ProblemError(
            401,
            "step_up_required",
            "sign in again to change agent autonomy",
            max_age=rt.settings.agents_step_up_seconds,
        )
    org_id = await _org(session, who, org)
    if body.scope not in ("me", "org"):
        raise invalid("scope is me or org")
    if body.scope == "org" and await _role(session, org_id, who.sub) not in MANAGERS:
        raise forbidden("only owners and admins set autonomy for the organization")
    profile = await service.set_profile(
        session,
        org_id=org_id,
        user_id=who.sub if body.scope == "me" else "",
        agent=agent,
        mode=body.mode,
        caps=body.caps,
        actor=who.sub,
    )
    return service.profile_view(profile)
