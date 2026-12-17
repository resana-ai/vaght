import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from vaght_api import __version__
from vaght_api.api.v1 import router as v1
from vaght_api.core_registration import register_until_done
from vaght_api.db import create_sessionmaker
from vaght_api.errors import install_problem_handlers, problem_only_openapi
from vaght_api.health import router as health
from vaght_api.idempotency import MemoryStore, RedisStore
from vaght_api.mcp import ToolDeps, build_mcp
from vaght_api.observability import setup_telemetry
from vaght_api.platform import Platform
from vaght_api.ratelimit import Limiter, PgLimiter, RedisLimiter, WithoutRateLimits
from vaght_api.services.calendars import CalendarGateway
from vaght_api.services.public import SlotCache
from vaght_api.services.reservations import MemoryReservations, RedisReservations
from vaght_api.settings import Settings, get_settings
from vaght_api.textguard import TextGuard


def build_platform(settings: Settings) -> Platform:
    if settings.platform_mode == "fake":
        from vaght_api.platform.fake import FakePlatform

        return FakePlatform()
    from vaght_api.platform.http import HttpPlatform

    return HttpPlatform(settings)


def create_app(platform: Platform | None = None) -> FastAPI:
    settings = get_settings()
    engine, sessionmaker = create_sessionmaker(
        str(settings.database_url),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )
    platform = platform or build_platform(settings)
    gateway = CalendarGateway(platform, settings, sessionmaker)
    slot_cache = SlotCache(settings.slot_cache_seconds)
    tool_deps = ToolDeps(
        sessionmaker=sessionmaker,
        platform=platform,
        gateway=gateway,
        settings=settings,
        cache=slot_cache,
    )
    mcp_server, mcp_app = build_mcp(settings, tool_deps)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        redis = Redis.from_url(str(settings.redis_url)) if settings.redis_url else None
        app.state.idempotency = RedisStore(redis) if redis else MemoryStore()
        app.state.reservations = RedisReservations(redis) if redis else MemoryReservations()
        tool_deps.reservations = app.state.reservations
        # counters live outside the request's transaction and, without Valkey, on their own small
        # pool: a request holding a connection must never wait for a second one from the same pool
        limiter_engine, limiter_sessions = create_sessionmaker(str(settings.database_url))
        limiter: Limiter = RedisLimiter(redis) if redis else PgLimiter(limiter_sessions)
        app.state.limiter = limiter if settings.rate_limits else WithoutRateLimits(limiter)
        registration = (
            asyncio.create_task(register_until_done(settings))
            if settings.platform_mode == "http" and settings.core_register
            else None
        )
        async with mcp_server.session_manager.run():
            try:
                yield
            finally:
                if registration is not None:
                    registration.cancel()
                app.state.shutting_down = True
                if redis is not None:
                    await redis.aclose()
                await platform.aclose()
                await engine.dispose()
                await limiter_engine.dispose()

    app = FastAPI(
        title="vaght API",
        version=__version__,
        description=(
            "Vaght (وقت): booking pages and meeting scheduling with a Jalali calendar, part of Resana AI. "
            "Conventions: README §7 of the Resana docs."
        ),
        lifespan=lifespan,
        openapi_tags=[
            {
                "name": "public",
                "description": "Booking pages, free times and bookings by token: no sign-in",
            },
            {"name": "me", "description": "The calling user and their permissions"},
            {"name": "event-types", "description": "Meeting types of a host or a team"},
            {"name": "bookings", "description": "Bookings as the host and coordinators see them"},
            {"name": "links", "description": "One-time links and holds for candidates"},
            {"name": "ops", "description": "Holidays, sudden closures, abuse (internal role)"},
        ],
        generate_unique_id_function=lambda route: route.name,  # operationId = function name
    )
    app.state.sessionmaker = sessionmaker
    tool_deps.app = app
    app.state.platform = platform
    app.state.settings = settings
    app.state.gateway = gateway
    app.state.slot_cache = slot_cache
    app.state.reservations = MemoryReservations()
    install_problem_handlers(app)
    problem_only_openapi(app)
    app.add_middleware(TextGuard)  # inside CORS, so its 422 carries the CORS headers too
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "ETag",
            "Location",
            "RateLimit-Limit",
            "RateLimit-Remaining",
            "RateLimit-Reset",
            "Retry-After",
        ],
    )
    app.include_router(health)
    app.include_router(v1, prefix="/v1")
    app.mount("/mcp", mcp_app)  # MCP server (Streamable HTTP) for the Core MCP gateway
    setup_telemetry(
        app,
        service_name="vaght-api",
        endpoint=settings.otel_endpoint,
        log_level=settings.log_level,
    )
    return app


def __getattr__(name: str) -> FastAPI:
    # `uvicorn vaght_api.main:app` builds the app lazily, so importing this module needs no env.
    if name == "app":
        return create_app()
    raise AttributeError(name)
