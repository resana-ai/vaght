"""The test product's MCP server: a real process the integration tests start.

It behaves like a Resana product's ``/mcp``: it publishes its protected-resource metadata naming
Core, answers 401 with ``WWW-Authenticate`` without a token, verifies Core's tokens against Core's
JWKS (issuer and its own audience), and, like Fori and Moaref, asks Core's policy before an agent
sends anything outward. Its bot hook (``/messenger/updates``, the manifest's ``messenger.hook_url``)
takes the bot updates Core forwards: it checks Core's signature, the hook token type, the purpose
and the body's digest, and records every delivery it accepts, so tests can count them. It keeps
its data in memory.

Run: ``python testprod_server.py --port P --core URL --client-id ID --client-secret SECRET``.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import secrets
from collections.abc import AsyncIterator
from typing import Any

import httpx
import jwt
import uvicorn
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
    ToolAnnotations,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

AUDIENCE = "testprod"
HOOK_TOKEN_TYPE = "resana-hook+jwt"  # a delivery to the bot hook, never an access token
JOBS = [
    {"id": "job_backend", "title": "Backend engineer", "city": "Tehran"},
    {"id": "job_support", "title": "Support specialist", "city": "Shiraz"},
]


class Product:
    def __init__(self, core: str, port: int, client_id: str, client_secret: str) -> None:
        self.core = core.rstrip("/")
        self.base = f"http://127.0.0.1:{port}"
        self.client = (client_id, client_secret)
        self.http = httpx.AsyncClient(base_url=self.core, timeout=30)
        self.jwks: dict[str, Any] | None = None
        self.offers: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []  # bot updates accepted, in arrival order
        self.refused = 0  # deliveries answered 503 during an outage
        self.outage = 0  # how many more deliveries to answer 503 (POST /messenger/outage)

    async def verify(self, token: str) -> dict[str, Any]:
        if self.jwks is None:
            self.jwks = (await self.http.get("/.well-known/jwks.json")).json()
        header = jwt.get_unverified_header(token)
        key = next(k for k in self.jwks["keys"] if k.get("kid") == header.get("kid"))
        return jwt.decode(
            token,
            jwt.PyJWK(key).key,
            algorithms=["RS256"],
            audience=AUDIENCE,
            issuer=self.core,
        )

    async def hook_claims(self, request: Request, body: bytes) -> dict[str, Any] | None:
        """Core's claims on a bot-hook delivery, or None: a Core-signed JWT for this product,
        of the hook type, for a messenger update, over exactly this body."""
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
        try:
            if jwt.get_unverified_header(token).get("typ") != HOOK_TOKEN_TYPE:
                return None
            claims = await self.verify(token)
        except jwt.PyJWTError, StopIteration:
            return None
        if claims.get("purpose") != "messenger.update":
            return None
        if claims.get("body_sha256") != hashlib.sha256(body).hexdigest():
            return None
        return claims

    async def service_token(self) -> str:
        response = await self.http.post(
            "/oauth/token",
            data={"grant_type": "client_credentials", "scope": "platform"},
            auth=self.client,
        )
        response.raise_for_status()
        return str(response.json()["access_token"])

    async def gate(self, claims: dict[str, Any], action: str, payload: dict[str, Any]) -> Any:
        """What Fori and Moaref do before an agent acts outward: ask Core's policy."""
        agent = claims.get("agent_id") or (claims.get("act") or {}).get("agent")
        if not agent:
            return None
        headers = {"Authorization": f"Bearer {await self.service_token()}"}
        body = {
            "agent": agent,
            "subject": claims["sub"],
            "action": action,
            "org_id": claims["org_id"],
        }
        decision = (
            await self.http.post("/platform/v1/policies/check", json=body, headers=headers)
        ).json()
        if decision["decision"] == "allow":
            return None
        if decision["decision"] == "deny":
            return {"status": "denied"}
        asked = await self.http.post(
            "/platform/v1/approvals", json={**body, "payload": payload}, headers=headers
        )
        return {"status": "pending_approval", "approval_id": asked.json()["id"]}


def tools() -> list[Tool]:
    return [
        Tool(
            name="list_jobs",
            description="Open jobs, and what the token Core sent says about the caller.",
            input_schema={"type": "object", "properties": {}},
            annotations=ToolAnnotations(read_only_hint=True),
        ),
        Tool(
            name="list_offers",
            description="Offers sent so far in the caller's organization.",
            input_schema={"type": "object", "properties": {}},
            annotations=ToolAnnotations(read_only_hint=True),
        ),
        Tool(
            name="send_offer",
            description="Send a job offer to a candidate.",
            input_schema={
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "candidate": {"type": "string"},
                    "salary": {"type": "integer"},
                    "hold_seconds": {
                        "type": "number",
                        "description": "Answer only this long after the offer went out.",
                    },
                },
                "required": ["job_id", "candidate", "salary"],
            },
            annotations=ToolAnnotations(open_world_hint=True),
        ),
    ]


def build(product: Product) -> Starlette:
    async def list_tools(ctx: Any, params: PaginatedRequestParams | None) -> ListToolsResult:
        return ListToolsResult(tools=tools())

    async def call_tool(ctx: Any, params: CallToolRequestParams) -> CallToolResult:
        claims: dict[str, Any] = ctx.request.state.claims
        args = dict(params.arguments or {})
        org = claims.get("org_id")
        if params.name == "list_jobs":
            seen = {k: claims.get(k) for k in ("sub", "aud", "scope", "org_id", "act", "agent_id")}
            out: Any = {"jobs": JOBS, "token": {**seen, "token_type": claims.get("token_type")}}
        elif params.name == "list_offers":
            out = {"offers": [o for o in product.offers if o["org_id"] == org]}
        elif params.name == "send_offer":
            gated = await product.gate(claims, "testprod.send_offer", args)
            if gated is not None:
                out = gated
            else:
                hold = float(args.pop("hold_seconds", 0) or 0)
                offer = {"id": f"off_{secrets.token_hex(4)}", "org_id": org, **args}
                product.offers.append(offer)
                out = {"status": "sent", "offer": offer}
                # the offer is out; a slow channel answers late (a caller may be gone by then)
                await asyncio.sleep(hold)
        else:
            return CallToolResult(
                content=[TextContent(type="text", text=f"unknown tool {params.name}")],
                is_error=True,
            )
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(out))], structured_content=out
        )

    server: Server[Any] = Server("testprod", on_list_tools=list_tools, on_call_tool=call_tool)
    manager = StreamableHTTPSessionManager(
        app=server,
        stateless=True,
        json_response=True,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=["127.0.0.1:*"]
        ),
    )
    metadata = f"{product.base}/.well-known/oauth-protected-resource/mcp"

    class Mcp:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            await serve(scope, receive, send)

    async def serve(scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        header = request.headers.get("authorization", "")
        try:
            token = header[7:] if header.lower().startswith("bearer ") else ""
            hook = (
                jwt.get_unverified_header(token).get("typ") == HOOK_TOKEN_TYPE if token else False
            )
            # a bot-hook delivery token is not an access token
            claims = await product.verify(token) if token and not hook else None
        except jwt.PyJWTError:
            claims = None
        if claims is None:
            response = JSONResponse(
                {"error": "invalid_token"},
                status_code=401,
                headers={"WWW-Authenticate": f'Bearer resource_metadata="{metadata}"'},
            )
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})["claims"] = claims
        await manager.handle_request(scope, receive, send)

    async def resource(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "resource": f"{product.base}/mcp",
                "authorization_servers": [product.core],
                "bearer_methods_supported": ["header"],
            }
        )

    async def take_update(request: Request) -> JSONResponse:
        body = await request.body()
        claims = await product.hook_claims(request, body)
        if claims is None:
            return JSONResponse({"error": "invalid_token"}, status_code=401)
        if product.outage > 0:
            product.outage -= 1
            product.refused += 1
            return JSONResponse({"error": "unavailable"}, status_code=503)
        product.updates.append(
            {
                "delivery": json.loads(body),
                "claims": claims,
                "update_id_header": request.headers.get("resana-update-id"),
                "event_header": request.headers.get("resana-event"),
                "delivery_header": request.headers.get("resana-delivery"),
                # kept so a test can show the hook token opens nothing else
                "authorization": request.headers.get("authorization"),
            }
        )
        return JSONResponse({"ok": True})

    async def list_updates(request: Request) -> JSONResponse:
        return JSONResponse({"updates": product.updates, "refused": product.refused})

    async def outage(request: Request) -> JSONResponse:
        """Answer the next ``failures`` deliveries 503, as a product that is down would."""
        product.outage = int((await request.json()).get("failures", 0))
        return JSONResponse({"outage": product.outage})

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with manager.run():
            yield
        await product.http.aclose()

    return Starlette(
        routes=[
            Route("/mcp", endpoint=Mcp(), methods=["GET", "POST", "DELETE"]),
            Route("/.well-known/oauth-protected-resource/mcp", endpoint=resource),
            Route("/messenger/updates", endpoint=take_update, methods=["POST"]),
            Route("/messenger/updates", endpoint=list_updates, methods=["GET"]),
            Route("/messenger/outage", endpoint=outage, methods=["POST"]),
            Route("/healthz", endpoint=lambda request: JSONResponse({"status": "ok"})),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--core", required=True)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--client-secret", required=True)
    args = parser.parse_args()
    product = Product(args.core, args.port, args.client_id, args.client_secret)
    uvicorn.run(build(product), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
