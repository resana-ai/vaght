"""``/mcp``: Core's MCP gateway over streamable HTTP (stateless, JSON responses).

Authorization follows the MCP specification:

- ``/.well-known/oauth-protected-resource`` and ``…/mcp`` (RFC 9728) name Core as the
  authorization server of the resource ``{public_url}/mcp``;
- a request without a valid token gets ``401`` with
  ``WWW-Authenticate: Bearer resource_metadata="…"``;
- only tokens whose audience includes ``{public_url}/mcp`` are accepted (clients ask for them
  with the RFC 8707 ``resource`` parameter); MCP clients register themselves (RFC 7591) and sign
  the person in with the authorization-code flow and PKCE.

The organization a session acts in is ``X-Resana-Org`` when the client sends it, else the person's
first organization. Products are reached with RFC 8693-exchanged tokens (:mod:`.tokens`).
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import jwt
import structlog
from fastapi import APIRouter, Request
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
)
from sqlalchemy import select
from starlette.requests import Request as StarletteRequest
from starlette.types import Receive, Scope, Send

from resana_core import scopes as core_scopes
from resana_core.mcp.gateway import Gateway, Principal
from resana_core.models import Membership, Org, User

if TYPE_CHECKING:
    from mcp.server.context import ServerRequestContext

    from resana_core.runtime import Runtime

log = structlog.get_logger(__name__)

STATE_KEY = "mcp_principal"
NO_ORG = "the person is not a member of that organization (X-Resana-Org) or of any"
# what an MCP client asks for: who the person is and the scopes of Core's tools (products' tools
# are reached with exchanged tokens and need no scope here)
SCOPES = ["openid", "profile", "email", "offline_access", *sorted(core_scopes.AGENT)]

router = APIRouter(tags=["mcp"])


def resource_url(rt: Runtime) -> str:
    return f"{rt.settings.public_url.rstrip('/')}/mcp"


def metadata_url(rt: Runtime) -> str:
    return f"{rt.settings.public_url.rstrip('/')}/.well-known/oauth-protected-resource/mcp"


def protected_resource(rt: Runtime) -> dict[str, Any]:
    return {
        "resource": resource_url(rt),
        "authorization_servers": [rt.settings.issuer.rstrip("/")],
        "bearer_methods_supported": ["header"],
        "scopes_supported": SCOPES,
        "resource_name": "Resana",
        "resource_documentation": f"{rt.settings.public_url.rstrip('/')}/docs",
    }


@router.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
async def protected_resource_metadata(request: Request) -> dict[str, Any]:
    return protected_resource(request.app.state.rt)


def _security(rt: Runtime) -> TransportSecuritySettings:
    public = urlsplit(rt.settings.public_url)
    hosts = {public.netloc}
    origins = {f"{public.scheme}://{public.netloc}"}
    for host in rt.settings.mcp_allowed_hosts:
        hosts |= {host, f"{host}:*"}
        origins |= {f"http://{host}", f"http://{host}:*", f"https://{host}", f"https://{host}:*"}
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=sorted(hosts),
        allowed_origins=sorted(origins),
    )


class McpEndpoint:
    """The ASGI app behind ``/mcp``; bound to the runtime and served for the app's lifetime."""

    def __init__(self) -> None:
        self._rt: Runtime | None = None
        self._manager: StreamableHTTPSessionManager | None = None
        self.gateway: Gateway | None = None

    @property
    def rt(self) -> Runtime:
        if self._rt is None:
            raise RuntimeError("/mcp is not serving")
        return self._rt

    @property
    def tools(self) -> Gateway:
        if self.gateway is None:
            raise RuntimeError("/mcp is not serving")
        return self.gateway

    @asynccontextmanager
    async def serving(self, rt: Runtime) -> AsyncIterator[None]:
        self._rt = rt
        self.gateway = rt.ai.tools
        server: Server[Any] = Server(
            "resana",
            version="1.0.0",
            title="Resana",
            instructions=rt.settings.mcp_instructions,
            on_list_tools=self._list_tools,
            on_call_tool=self._call_tool,
        )
        self._manager = StreamableHTTPSessionManager(
            app=server, stateless=True, json_response=True, security_settings=_security(rt)
        )
        async with self._manager.run():
            yield
        self._manager = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._rt is None or self._manager is None:
            await _respond(send, 503, {"error": "unavailable"})
            return
        request = StarletteRequest(scope, receive)
        principal, problem = await self._authenticate(request)
        if principal is None and problem == NO_ORG:
            await _respond(send, 403, {"error": "forbidden", "error_description": problem})
            return
        if principal is None:
            await self._unauthorized(send, problem)
            return
        scope.setdefault("state", {})[STATE_KEY] = principal
        await self._manager.handle_request(scope, receive, send)

    async def _unauthorized(self, send: Send, problem: str | None) -> None:
        challenge = f'Bearer resource_metadata="{metadata_url(self.rt)}"'
        if problem:
            challenge += f', error="invalid_token", error_description="{problem}"'
        await _respond(
            send,
            401,
            {"error": "invalid_token" if problem else "unauthorized", "error_description": problem},
            [(b"www-authenticate", challenge.encode())],
        )

    async def _authenticate(self, request: StarletteRequest) -> tuple[Principal | None, str | None]:
        rt = self.rt
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            return None, None
        try:
            claims = await rt.keys.verify(header[7:].strip(), audience=resource_url(rt))
        except jwt.PyJWTError:
            return None, "the token is invalid, expired or not issued for this resource"
        if claims.get("token_type") in ("service", "exchanged"):
            return None, "this resource needs a person's token"
        async with rt.sessionmaker() as session:
            user = await session.get(User, str(claims.get("sub") or ""))
            if user is None or user.disabled_at is not None:
                return None, "the account is not available"
            wanted = request.headers.get("x-resana-org")
            query = (
                select(Membership.org_id)
                .join(Org, Org.id == Membership.org_id)
                .where(Membership.user_id == user.id, Org.deleted_at.is_(None))
                .order_by(Membership.created_at)
            )
            orgs = list((await session.scalars(query)).all())
        org_id = wanted if wanted in orgs else (orgs[0] if orgs and not wanted else None)
        if org_id is None:
            return None, NO_ORG
        client_id = str(claims.get("client_id") or claims.get("azp") or "")
        agent = str(claims.get("agent_id") or f"agt_{client_id}")
        act = claims.get("act")
        return (
            Principal(
                user_id=user.id,
                org_id=org_id,
                agent=agent,
                client_id=client_id,
                scope=str(claims.get("scope") or ""),
                locale=user.locale or "en",
                act=act if isinstance(act, dict) else None,
            ),
            None,
        )

    @staticmethod
    def _principal(ctx: ServerRequestContext[Any, Any]) -> Principal:
        request = ctx.request
        principal = request.state.mcp_principal if request is not None else None
        if not isinstance(principal, Principal):
            raise PermissionError("no principal on this request")
        return principal

    async def _list_tools(
        self, ctx: ServerRequestContext[Any, Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        specs = await self.tools.tools(self._principal(ctx))
        return ListToolsResult(tools=[s.mcp() for s in specs])

    async def _call_tool(
        self, ctx: ServerRequestContext[Any, Any], params: CallToolRequestParams
    ) -> CallToolResult:
        outcome = await self.tools.call(
            self._principal(ctx), params.name, dict(params.arguments or {})
        )
        return outcome.mcp(self.rt.settings.agents_tool_result_chars)


async def _respond(
    send: Send,
    status: int,
    body: dict[str, Any],
    headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    raw = json.dumps({k: v for k, v in body.items() if v is not None}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(raw)).encode()),
                (b"cache-control", b"no-store"),
                *(headers or []),
            ],
        }
    )
    await send({"type": "http.response.body", "body": raw})
