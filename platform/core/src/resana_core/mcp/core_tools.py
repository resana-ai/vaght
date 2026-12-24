"""Core's own MCP tools (``core.*``). Each one is a thin call into a Core service, scoped to the
caller's organization and person; the gateway applies policy and the ledger around it."""

from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from resana_core.agents import approvals, policy, service
from resana_core.agents.approvals import ApprovalRequest
from resana_core.errors import invalid, not_found
from resana_core.mcp.gateway import CoreTool, ToolContext, ToolSpec
from resana_core.models import AgentRun, Approval, Membership, Org, User
from resana_core.sandbox.service import FileIn, Owner
from resana_core.services import marketplace, matching, network

if TYPE_CHECKING:
    from resana_core.runtime import Runtime


def _spec(
    name: str,
    description: str,
    tool_class: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
    title: str | None = None,
) -> ToolSpec:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return ToolSpec(
        name=f"core.{name}",
        product="core",
        tool=name,
        title=title,
        description=description,
        input_schema=schema,
        annotations={"readOnlyHint": tool_class == "read"},
        tool_class=tool_class,
    )


STR = {"type": "string"}
STRS = {"type": "array", "items": {"type": "string"}}


def _int(args: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = args.get(name, default)
    if value is None:
        return default
    return max(low, min(high, int(value)))


async def whoami(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    user = await ctx.session.get(User, p.user_id)
    org = await ctx.session.get(Org, p.org_id)
    role = await ctx.session.scalar(
        select(Membership.role).where(
            Membership.org_id == p.org_id, Membership.user_id == p.user_id
        )
    )
    return {
        "user_id": p.user_id,
        "name": user.name if user else None,
        "locale": user.locale if user else p.locale,
        "org_id": p.org_id,
        "org_name": org.name if org else None,
        "role": role,
        "agent": p.agent,
        "run_id": p.run_id,
    }


async def list_products(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    registry = await ctx.rt.registry()
    locale = ctx.principal.locale
    return {
        "items": [
            {
                "id": entry.id,
                "name": entry.name.get(locale) or entry.name.get("en"),
                "url": entry.public_url,
                "tools": bool(entry.mcp.get("url")),
            }
            for entry in registry.products.values()
        ]
    }


async def search_jobs(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    page = _int(args, "page", 1, 1, 100)
    rows, total = await marketplace.search(
        ctx.session,
        q=args.get("q"),
        city=args.get("city"),
        remote=args.get("remote"),
        page=page,
        per_page=_int(args, "per_page", 10, 1, 50),
    )
    return {
        "total": total,
        "page": page,
        "items": [
            {
                "id": job.id,
                "product": job.product,
                "external_id": job.external_id,
                "org_name": org.name,
                "title": job.title,
                "city": job.city,
                "remote_type": job.remote_type,
                "employment_type": job.employment_type,
                "seniority": job.seniority,
                "skills": job.skills,
            }
            for job, org in rows
        ],
    }


async def search_talent(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await network.search(
        ctx.session,
        ctx.rt,
        q=str(args.get("q") or ""),
        skills=[str(s) for s in args.get("skills") or []],
        roles=[str(r) for r in args.get("roles") or []],
        cities=[str(c) for c in args.get("cities") or []],
        remote_ok=args.get("remote_ok"),
        min_years=args.get("min_years"),
        limit=_int(args, "limit", 10, 1, 50),
        offset=_int(args, "offset", 0, 0, 10_000),
        product="core",
        org_id=ctx.principal.org_id,
    )


async def get_profile(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await network.profile_for_org(ctx.session, str(args["profile_id"]), ctx.principal.org_id)


async def match_score(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await matching.requirements(
        ctx.rt,
        wanted=dict(args.get("requirements") or {}),
        candidate=dict(args.get("candidate") or {}),
        product="core",
        org_id=ctx.principal.org_id,
    )


async def request_approval(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    title = str(args.get("title") or "").strip()
    if not title:
        raise invalid("an approval needs a title")
    approval, created = await approvals.create(
        ctx.session,
        ctx.rt.settings,
        ApprovalRequest(
            org_id=p.org_id,
            product="core",
            action=f"core.{str(args.get('kind') or 'decision')[:60]}",
            tool_class="read",
            agent=p.agent,
            subject=f"user:{p.user_id}",
            kind="agent_question",
            title=title[:300],
            summary=str(args.get("summary") or "")[:4000] or None,
            payload=dict(args.get("details") or {}),
            editable=[str(f) for f in args.get("editable") or []],
            requested_by=p.agent,
            run_id=p.run_id,
        ),
    )
    if created:
        await approvals.notify_deciders(ctx.session, ctx.rt, approval)
    return approvals.view(approval)


async def list_approvals(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    query = select(Approval).where(Approval.org_id == p.org_id, Approval.on_behalf_of == p.user_id)
    if args.get("status"):
        query = query.where(Approval.status == str(args["status"]))
    if p.run_id and args.get("this_run_only", True):
        query = query.where(Approval.run_id == p.run_id)
    rows = (
        await ctx.session.scalars(
            query.order_by(Approval.created_at.desc()).limit(_int(args, "limit", 20, 1, 100))
        )
    ).all()
    return {"items": [approvals.view(a) for a in rows]}


async def start_agent_run(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    registry = await ctx.rt.registry()
    agent = str(args.get("agent") or "resana.hire_copilot")
    definition = ctx.rt.ai.definitions.get(registry, agent)
    if definition is None or definition.executor != "core":
        raise not_found("agent")
    playbook = args.get("playbook")
    if playbook and definition.playbook(str(playbook)) is None:
        raise invalid("unknown playbook", field="playbook")
    run_input: dict[str, Any] = {"message": str(args.get("message") or "")}
    if playbook:
        run_input["playbook"] = str(playbook)
        run_input["inputs"] = dict(args.get("inputs") or {})
    if not run_input["message"] and not playbook:
        raise invalid("say what the run should do (message) or pick a playbook")
    run, _ = await service.create_run(
        ctx.session,
        ctx.rt.settings,
        org_id=p.org_id,
        definition=definition,
        run_input=run_input,
        title=args.get("title"),
        requested_by=p.agent,
        on_behalf_of=p.user_id,
        autonomy=policy.stricter_mode(args.get("autonomy"), p.autonomy)
        if args.get("autonomy") or p.autonomy
        else None,
        budget=None,
        scopes=p.scope.split(),
        idempotency_key=None,
        product="core",
    )
    return service.run_view(run)


async def get_agent_run(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    run = await ctx.session.get(AgentRun, str(args["run_id"]))
    if run is None or run.org_id != p.org_id or run.on_behalf_of != p.user_id:
        raise not_found("run")
    steps = await service.steps_after(
        ctx.session, run.id, max(0, run.step_seq - _int(args, "last_steps", 10, 0, 50))
    )
    return {
        **service.run_view(run, approvals=await service.pending_approvals(ctx.session, run.id)),
        "steps": [service.step_view(s) for s in steps],
    }


async def remember(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    item = await service.remember(
        ctx.session,
        ctx.rt.settings,
        org_id=p.org_id,
        user_id=p.user_id,
        agent=p.agent,
        key=str(args.get("key") or ""),
        value=str(args.get("value") or ""),
        source=p.run_id or p.client_id,
    )
    return service.memory_view(item)


async def recall(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    items = await service.recall(
        ctx.session,
        org_id=p.org_id,
        user_id=p.user_id,
        agent=p.agent,
        query=args.get("query"),
    )
    return {"items": [service.memory_view(i) for i in items]}


async def run_code(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    p = ctx.principal
    files = [
        FileIn(str(f.get("path") or ""), str(f.get("content") or "").encode())
        for f in args.get("files") or []
        if isinstance(f, dict)
    ]
    owner = Owner(
        org_id=p.org_id,
        product=p.product,
        created_by=f"user:{p.user_id}",
        actor={"type": "agent", "id": p.agent, "on_behalf_of": p.user_id},
        run_id=p.run_id,
    )
    return await ctx.rt.ai.sandboxes.run_code(
        owner,
        language=str(args.get("language") or "python"),
        code=str(args.get("code") or ""),
        files=files,
        outputs=[str(o) for o in args.get("outputs") or []],
        seconds=args.get("timeout_seconds"),
        egress=_egress_of(args),
    )


def _egress_of(args: dict[str, Any]) -> list[str]:
    egress = args.get("egress") or []
    if not isinstance(egress, list):
        raise invalid("egress takes a list of hosts", field="egress")
    return [str(h) for h in egress]


def run_code_class(rt: Runtime, args: dict[str, Any]) -> str:
    """``read`` while the code has no network; ``outward`` once it asks for any, since code that
    can reach the network has effects outside Resana. A host it may not have fails here, before
    anyone is asked to approve it."""
    egress = rt.ai.sandboxes.check_egress(_egress_of(args))
    return "outward" if egress else "read"


CORE_TOOLS: list[CoreTool] = [
    CoreTool(
        _spec(
            "whoami",
            "Who you act for: the person, their organization and role, and this agent.",
            "read",
        ),
        whoami,
    ),
    CoreTool(
        _spec("list_products", "The Resana products this organization can use.", "read"),
        list_products,
    ),
    CoreTool(
        _spec(
            "search_jobs",
            "Search open jobs on the Resana marketplace.",
            "read",
            {
                "q": STR,
                "city": STR,
                "remote": {"type": "string", "enum": ["remote", "hybrid", "onsite"]},
                "page": {"type": "integer", "minimum": 1},
                "per_page": {"type": "integer", "minimum": 1, "maximum": 50},
            },
        ),
        search_jobs,
    ),
    CoreTool(
        _spec(
            "search_talent",
            "Search people who made their profile discoverable in the Resana talent network. "
            "Only the fields each person chose to show are returned.",
            "read",
            {
                "q": STR,
                "skills": STRS,
                "roles": STRS,
                "cities": STRS,
                "remote_ok": {"type": "boolean"},
                "min_years": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "offset": {"type": "integer", "minimum": 0},
            },
        ),
        search_talent,
    ),
    CoreTool(
        _spec(
            "get_profile",
            "One talent-network profile, with the fields its owner shows to this organization.",
            "read",
            {"profile_id": STR},
            ["profile_id"],
        ),
        get_profile,
    ),
    CoreTool(
        _spec(
            "match_score",
            "Score a candidate against a role's requirements, with the evidence for each "
            "requirement. Rules decide; the model only finds evidence.",
            "read",
            {
                "requirements": {
                    "type": "object",
                    "properties": {
                        "must_have": STRS,
                        "nice_to_have": STRS,
                        "min_years": {"type": "integer"},
                    },
                },
                "candidate": {
                    "type": "object",
                    "description": "skills, experience_years, headline, summary, resume_text",
                },
            },
            ["requirements", "candidate"],
        ),
        match_score,
    ),
    CoreTool(
        _spec(
            "request_approval",
            "Ask the person you work for to decide something before you go on (for example "
            "to confirm a shortlist). Actions of class outward and critical ask by themselves.",
            "read",
            {
                "title": STR,
                "summary": STR,
                "kind": STR,
                "details": {"type": "object"},
                "editable": STRS,
            },
            ["title"],
        ),
        request_approval,
    ),
    CoreTool(
        _spec(
            "list_approvals",
            "Approvals you asked for and their decisions.",
            "read",
            {
                "status": {
                    "type": "string",
                    "enum": ["pending", "approved", "rejected", "changes_requested", "expired"],
                },
                "this_run_only": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
        ),
        list_approvals,
    ),
    CoreTool(
        ToolSpec(
            name="core.run_code",
            product="core",
            tool="run_code",
            title="Run code",
            description=(
                "Run a short Python or shell program in a fresh sandbox with no network and "
                "return its exit code, output and the files it wrote that you ask for. Use it "
                "for calculations, data analysis and checking code. Files you pass are put in "
                "the working folder; the sandbox is gone afterwards. Only if the code must "
                "reach the network, list the hosts in egress: the call is then outward and "
                "waits for a person to approve it."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "language": {"type": "string", "enum": ["python", "shell"]},
                    "code": {"type": "string", "maxLength": 200_000},
                    "files": {
                        "type": "array",
                        "maxItems": 20,
                        "items": {
                            "type": "object",
                            "properties": {"path": STR, "content": STR},
                            "required": ["path", "content"],
                            "additionalProperties": False,
                        },
                    },
                    "outputs": {"type": "array", "items": STR, "maxItems": 20},
                    "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 600},
                    "egress": {"type": "array", "items": STR, "maxItems": 20},
                },
                "required": ["code"],
                "additionalProperties": False,
            },
            # the class of each call is decided from its egress (run_code_class); the hints
            # describe the tool's reach as a whole
            annotations={
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": False,
                "openWorldHint": True,
            },
            tool_class="read",
        ),
        run_code,
        transactional=False,
        classify=run_code_class,
    ),
    CoreTool(
        _spec(
            "start_agent_run",
            "Start a Core agent (by default Hire Copilot) on a goal or a playbook; it runs in "
            "the background and asks for approvals as needed.",
            "write",
            {
                "agent": STR,
                "message": STR,
                "playbook": STR,
                "inputs": {"type": "object"},
                "title": STR,
                "autonomy": {
                    "type": "string",
                    "enum": ["observe", "suggest", "act_with_approval", "autonomous_within_limits"],
                },
            },
        ),
        start_agent_run,
    ),
    CoreTool(
        _spec(
            "get_agent_run",
            "Status, pending approvals and latest steps of a run you started.",
            "read",
            {"run_id": STR, "last_steps": {"type": "integer", "minimum": 0, "maximum": 50}},
            ["run_id"],
        ),
        get_agent_run,
    ),
    CoreTool(
        _spec(
            "remember",
            "Remember a fact or preference of the person you work for, across runs. They can "
            "see and delete it.",
            "write",
            {"key": STR, "value": STR},
            ["key", "value"],
        ),
        remember,
    ),
    CoreTool(
        _spec(
            "recall",
            "What you remembered for this person (optionally matching a word).",
            "read",
            {"query": STR},
        ),
        recall,
    ),
]
