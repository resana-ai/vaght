import asyncio
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import structlog
import yaml
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from starlette.routing import Route

from resana_core import registry, scopes
from resana_core.agents import worker as agent_worker
from resana_core.api import (
    contracts,
    oidc,
    v1_agents,
    v1_ai,
    v1_identity,
    v1_integrations,
    v1_outreach,
    v1_products,
    v1_sandboxes,
    v1_services,
)
from resana_core.errors import ProblemError, problem_handler
from resana_core.i18n import Translator
from resana_core.kit.bus import Publisher
from resana_core.kit.httpmetrics import HttpMetrics
from resana_core.kit.telemetry import setup_logging
from resana_core.mcp import server as mcp_server
from resana_core.mcp.server import McpEndpoint
from resana_core.runtime import Runtime
from resana_core.services import ai, oauth
from resana_core.settings import Settings, get_settings
from resana_core.templating import web_env
from resana_core.web import (
    routes_account,
    routes_admin,
    routes_auth,
    routes_copilot,
    routes_market,
    routes_org,
)
from resana_core.web.core import SignInRequiredError, locale_for
from resana_core.workers import runner, scheduler

log = structlog.get_logger(__name__)

ROOT = Path(__file__).resolve().parent
PROMPTS = ROOT.parent.parent / "prompts"
JSON_PREFIXES = (
    "/platform/",
    "/oauth/token",
    "/oauth/register",
    "/oauth/revoke",
    "/oauth/introspect",
    "/oauth/userinfo",
    "/.well-known",
    "/contracts/",
    "/webhooks/",  # provider callbacks (SMS carrier, messenger bots) answer problems, not pages
)


async def register_core_prompts(rt: Runtime) -> None:
    directory = Path(rt.settings.prompts_dir) if rt.settings.prompts_dir else PROMPTS
    if not directory.exists():
        return
    async with rt.sessionmaker() as session, session.begin():
        for path in sorted(directory.glob("*.yaml")):
            spec = yaml.safe_load(path.read_text(encoding="utf-8"))
            await ai.register_prompt(
                session,
                product="core",
                prompt_id=str(spec["id"]),
                spec={
                    "title": spec["title"],
                    "system": spec["system"],
                    "user": spec["user"],
                    "output_schema": spec["output_schema"],
                    "params": spec.get("params") or {},
                },
                registered_by="core",
            )


async def bootstrap(rt: Runtime) -> None:
    async with rt.sessionmaker() as session, session.begin():
        await registry.sync_files(session, rt.settings)
        copilot = routes_copilot.copilot_client(rt.settings)
        await oauth.bootstrap_clients(
            session, [*rt.settings.clients, *([copilot] if copilot else [])]
        )
    rt.invalidate_registry()
    await register_core_prompts(rt)


def _is_json(request: Request) -> bool:
    path = request.url.path
    return path.startswith(JSON_PREFIXES) or "application/json" in request.headers.get("accept", "")


async def _problem(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, ProblemError):
        raise exc
    if _is_json(request):
        return await problem_handler(request, exc)
    t = Translator(locale_for(request))
    key = f"errors.{exc.code}"
    html = web_env.get_template("error.html").render(
        t=t,
        lang=t.locale,
        dir=t.dir,
        user=None,
        avatar=None,
        csrf="",
        brand=t("brand"),
        path=request.url.path,
        lang_fa="?lang=fa",
        lang_en="?lang=en",
        is_dev=False,
        title=t("errors.generic_title"),
        message=t(key) if t.has(key) else exc.detail,
    )
    return Response(html, status_code=exc.status, media_type="text/html")


async def _sign_in(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, SignInRequiredError):
        raise exc
    return RedirectResponse(f"/signin?{urlencode({'next': exc.next_url})}", status_code=303)


def create_app(
    settings: Settings | None = None,
    *,
    publisher: Publisher | None = None,
    runtime: Runtime | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    mcp_endpoint = McpEndpoint()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logging("resana-core", settings.log_level, json=settings.log_json)
        rt = runtime or Runtime.build(settings, publisher=publisher)
        app.state.rt = rt
        background: list[asyncio.Task[Any]] = []
        stopping = asyncio.Event()
        if runtime is None:
            await rt.start()
        await bootstrap(rt)
        if settings.workers_embedded and runtime is None:
            background.append(asyncio.create_task(runner.run(rt, port=8019, inbound_smtp=True)))
            background.append(asyncio.create_task(scheduler.run(rt, port=None, stop=stopping)))
        agents_stop = asyncio.Event()
        agents = (
            asyncio.create_task(agent_worker.embedded(rt, agents_stop))
            if settings.agents_embedded
            else None
        )
        try:
            async with mcp_endpoint.serving(rt):
                yield
        finally:
            stopping.set()
            agents_stop.set()
            if agents is not None:
                await agents
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            if runtime is None and not background:
                await rt.stop()

    app = FastAPI(
        title="Resana Core",
        summary="Identity, organizations, billing, consent, communications, files, documents, AI and integrations.",
        version=version("resana-core"),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Resana-Org", "Idempotency-Key"],
            allow_credentials=False,
        )
    app.add_middleware(HttpMetrics)
    app.add_exception_handler(ProblemError, _problem)
    app.add_exception_handler(SignInRequiredError, _sign_in)
    app.mount("/static", StaticFiles(directory=ROOT / "web" / "static"), name="static")
    app.router.routes.append(
        Route("/mcp", endpoint=mcp_endpoint, methods=["GET", "POST", "DELETE"], name="mcp")
    )
    for router in (
        oidc.router,
        contracts.router,
        mcp_server.router,
        v1_identity.router,
        v1_services.router,
        v1_ai.router,
        v1_agents.router,
        v1_sandboxes.router,
        v1_integrations.router,
        v1_products.router,
        v1_outreach.router,
        v1_outreach.callbacks,
        routes_auth.router,
        routes_account.router,
        routes_org.router,
        routes_admin.router,
        routes_market.router,
        routes_copilot.router,
    ):
        app.include_router(router)
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        """FastAPI's document plus Core's OAuth scheme and every operation's scopes."""
        cached = app.openapi_schema is not None
        document = generate()
        return document if cached else scopes.openapi(document, settings.public_url)

    app.openapi = openapi  # type: ignore[method-assign]

    @app.get("/healthz", include_in_schema=False)
    @app.get("/livez", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(request: Request) -> JSONResponse:
        rt: Runtime = request.app.state.rt
        checks: dict[str, bool] = {}
        try:
            async with rt.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            checks["database"] = True
        except Exception:
            checks["database"] = False
        checks["storage"] = await rt.storage.ready()
        ok = all(checks.values())
        return JSONResponse(
            {"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503
        )

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        """Prometheus metrics; with CORE_METRICS_TOKEN set, only for that bearer token (the API
        port is public behind the ingress, the worker's and scheduler's ports are not)."""
        if settings.metrics_token is not None:
            sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            expected = settings.metrics_token.get_secret_value()
            if not hmac.compare_digest(sent.encode(), expected.encode()):
                raise ProblemError(401, "unauthorized", "metrics need the metrics token")
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> RedirectResponse:
        return RedirectResponse("/static/img/resana-favicon.svg", status_code=301)

    return app
