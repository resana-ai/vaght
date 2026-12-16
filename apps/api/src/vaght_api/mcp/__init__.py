"""MCP server of this product, mounted at ``/mcp`` (Streamable HTTP, stateless JSON).

Core's MCP gateway publishes the tools as ``vaght.<tool>`` and enforces each tool's authority class
(README §5). Tools here authenticate exactly like REST (same token, same scope) and answer
``pending_approval`` / ``requires_human`` per the contract instead of acting on their own.
"""

import functools
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from types import SimpleNamespace
from typing import Any, cast

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError as SdkToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.types import ASGIApp

from vaght_api import __version__
from vaght_api.db import SessionMaker
from vaght_api.errors import Problem
from vaght_api.platform import Platform
from vaght_api.security import Principal, ensure_relation, principal_from_claims
from vaght_api.security import decode_token as decode_token  # the registry reads it from here
from vaght_api.settings import Settings

# the approval a tool call runs under (set by ``gate``), for the booking's history
APPROVAL: ContextVar[str | None] = ContextVar("vaght_approval", default=None)


def from_argument[F: Callable[..., Awaitable[Any]]](fn: F) -> F:
    """The spec names a tool argument ``from``, a Python keyword: write the parameter as
    ``from_: Annotated[str, Field(alias="from")]`` and the tool answers to ``from`` on the wire
    (the MCP SDK calls a tool with the alias as the keyword)."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        if "from" in kwargs:
            kwargs["from_"] = kwargs.pop("from")
        return await fn(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


class Authority(StrEnum):
    READ = "read"
    WRITE = "write"
    OUTWARD = "outward"
    CRITICAL = "critical"


@dataclass
class ToolDeps:
    sessionmaker: SessionMaker
    platform: Platform
    gateway: Any = None  # CalendarGateway
    reservations: Any = None  # ReservationStore
    settings: Any = None
    cache: Any = None  # SlotCache
    app: Any = None  # the API itself: actions call its routes in this process


class ToolError(SdkToolError):
    """Shown to the agent as a tool error; carries the RFC 9457 slug for machines."""

    def __init__(self, slug: str, message: str) -> None:
        super().__init__(f"{slug}: {message}")
        self.slug = slug


async def authorize(
    ctx: Context, tool_deps: ToolDeps, *, scope: str, relations: tuple[str, ...] = ("member",)
) -> Principal:
    """Same checks as the REST endpoint the tool mirrors: valid token, scope, org relation."""
    request = ctx.request_context.request
    if request is None:
        raise ToolError("unauthenticated", "Authentication required")
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise ToolError("unauthenticated", "Authentication required")
    token = auth[7:]
    try:
        principal = principal_from_claims(
            await decode_token(token), token, request.headers.get("x-resana-org")
        )
        if scope not in principal.scopes:
            raise ToolError("insufficient-scope", f"Missing scope {scope}")
        await ensure_relation(tool_deps.platform, principal, *relations)
    except Problem as exc:
        raise ToolError(exc.slug, exc.title) from exc
    return principal


async def count_call(tool_deps: ToolDeps, principal: Principal) -> None:
    """The tools' own rate limit, per person and agent. A mounted server has its own ``app`` on the
    request, so the counter comes from the API that the tools belong to."""
    from vaght_api.ratelimit import check

    if getattr(getattr(tool_deps.app, "state", None), "limiter", None) is not None:
        request = cast(Request, SimpleNamespace(app=tool_deps.app))
        await check(request, None, "mcp", f"{principal.agent or 'person'}:{principal.sub}")


def arguments_of(ctx: Any) -> dict[str, Any]:
    """The tool's arguments exactly as they arrived, before any default of ours. Core compares them
    with what the person approved, so nothing may be added, left out or put in another form."""
    params = ctx.request_context.params or {}
    return dict(params.get("arguments") or {})


async def gate(
    tool_deps: ToolDeps,
    principal: Principal,
    *,
    authority: Authority,
    action: str,
    arguments: dict[str, Any],
    summary: str,
    draft_id: str | None = None,
) -> dict[str, Any] | None:
    """Return the contract response instead of acting, or ``None`` when the tool may proceed.

    - ``critical``: never executed from MCP → ``{"status": "requires_human", "draft_id": …}``.
    - ``outward`` by an agent outside its autonomy limits → ``{"status": "pending_approval",
    "approval_id": …}``.

    ``arguments`` (see ``arguments_of``) goes unchanged into both the policy question and the
    approval: a pass is used only for the content a person approved. Names and other words for the
    person go in ``summary``. The approval carries no run id: Core leaves the pass only without one.
    """
    if authority is Authority.CRITICAL:
        return {"status": "requires_human", "draft_id": draft_id}
    if authority is Authority.OUTWARD and principal.agent is not None:
        platform = tool_deps.platform
        result = await platform.policy_check(
            agent=principal.agent,
            on_behalf_of=principal.sub,
            action=action,
            org_id=principal.org_id,
            run_id=principal.run_id,
            arguments=arguments,
        )
        APPROVAL.set(result.approval_id)
        if result.decision == "deny":
            raise ToolError("forbidden", "Not allowed by the autonomy policy")
        if result.decision == "approval":
            approval_id = await platform.request_approval(
                agent=principal.agent,
                on_behalf_of=principal.sub,
                action=action,
                summary=summary,
                payload=arguments,
                org_id=principal.org_id,
            )
            return {"status": "pending_approval", "approval_id": approval_id}
    return None


def build_mcp(settings: Settings, tool_deps: ToolDeps) -> tuple[MCPServer[Any], ASGIApp]:
    from vaght_api.mcp.once import OnceServer
    from vaght_api.mcp.tools import CATALOG, register

    server = OnceServer(
        "vaght",
        version=__version__,
        instructions=(
            "vaght tools. Respect the authority class of every tool; critical actions need a person."
        ),
    )
    server.deps = tool_deps
    server.changing = frozenset(
        name for name, (authority, _) in CATALOG.items() if authority is not Authority.READ
    )
    register(server, tool_deps)
    app = server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=settings.mcp_allowed_hosts),
    )
    return server, app
