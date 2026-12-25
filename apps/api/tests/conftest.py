"""Shared fixtures: a real PostgreSQL 18 (Testcontainers), migrations, a non-superuser app role (so
Row-Level Security and the exclusion constraint are actually enforced), the fake Platform and
authenticated HTTP clients."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")  # the Ryuk image is not pulled here
os.environ.setdefault("VAGHT_DATABASE_URL", "postgresql+asyncpg://unused:unused@localhost:1/x")
os.environ.setdefault("VAGHT_OIDC_ISSUER", "https://id.test/resana")
os.environ.setdefault("VAGHT_OIDC_JWKS_URL", "https://id.test/resana/jwks")
os.environ.setdefault("VAGHT_SECRET_KEY", "test-secret-key-test-secret-key-0000")
os.environ.setdefault("VAGHT_PLATFORM_MODE", "fake")
os.environ.setdefault("VAGHT_ENV", "test")
os.environ.setdefault("VAGHT_TEST_CALENDAR", "true")

from vaght_api.platform.fake import FakePlatform
from vaght_api.security import Principal, current_principal
from vaght_api.settings import get_settings

POSTGRES_IMAGE = os.environ.get("TEST_POSTGRES_IMAGE", "postgres:18-alpine")
APP_ROLE, APP_PASSWORD = "vaght_app", "vaght_app"

ALL_SCOPES = frozenset(
    {
        "vaght.availability:read",
        "vaght.event_types:read",
        "vaght.event_types:write",
        "vaght.schedules:read",
        "vaght.schedules:write",
        "vaght.calendars:write",
        "vaght.bookings:read",
        "vaght.bookings:write",
        "vaght.links:write",
        "vaght.teams:write",
        "vaght.reports:read",
    }
)
OPS_SCOPES = frozenset({"vaght.ops:write"})
# 2026-10-01 09:30 in Tehran (a Thursday): bookings are made for the Saturday after
FROZEN_AT = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


async def _create_app_role(owner_url: str) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(owner_url)
    async with engine.begin() as conn:
        await conn.execute(
            text(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_PASSWORD}' NOSUPERUSER NOBYPASSRLS")
        )
        await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}"))
        await conn.execute(
            text(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
            )
        )
        await conn.execute(
            text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
        )
    await engine.dispose()


@contextmanager
def _test_postgres() -> Iterator[str]:
    """Use an isolated loopback test cluster in OpenSandbox, or Testcontainers by default."""
    if url := os.getenv("TEST_DISPOSABLE_POSTGRES"):
        from sqlalchemy.engine import make_url

        db = make_url(url)
        if (
            db.drivername != "postgresql+asyncpg"
            or db.host != "127.0.0.1"
            or db.query
            or not (db.database or "").startswith("test_vaght_")
        ):
            raise ValueError(
                "Expected a disposable loopback test_vaght_ database without connection overrides"
            )
        yield url
        return

    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(POSTGRES_IMAGE, driver="asyncpg") as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def database_urls() -> Iterator[tuple[str, str]]:
    """(owner url, app-role url). Owner runs migrations; the app role is subject to RLS."""
    from alembic import command

    from vaght_api.migrate import config

    with _test_postgres() as owner_url:
        command.upgrade(config(owner_url), "head")
        asyncio.run(_create_app_role(owner_url))
        user_part, host_part = owner_url.split("@", 1)
        scheme = user_part.split("://", 1)[0]
        yield owner_url, f"{scheme}://{APP_ROLE}:{APP_PASSWORD}@{host_part}"


@pytest.fixture(autouse=True)
def frozen_clock() -> Iterator[datetime]:
    from vaght_api import clock

    clock.freeze(FROZEN_AT)
    yield FROZEN_AT
    clock.reset()


@pytest.fixture
def platform() -> FakePlatform:
    return FakePlatform()


@pytest.fixture
async def app(
    database_urls: tuple[str, str], platform: FakePlatform, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    monkeypatch.setenv("VAGHT_DATABASE_URL", database_urls[1])
    get_settings.cache_clear()
    from vaght_api.main import create_app

    application = create_app(platform=platform)
    async with application.router.lifespan_context(application):
        yield application
    get_settings.cache_clear()


type AsUser = Callable[..., Principal]


@pytest.fixture
def as_user(app: FastAPI) -> AsUser:
    """Switch the authenticated caller: ``as_user("usr_01SAMAN…", scopes={...})``."""
    from vaght_api.platform.personas import NEGAR, ORG

    def switch(
        sub: str = NEGAR,
        org: str | None = ORG,
        scopes: frozenset[str] = ALL_SCOPES,
        agent: str | None = None,
        kind: str = "user",
    ) -> Principal:
        principal = Principal(
            sub=sub,
            scopes=frozenset(scopes),
            org_id=org,
            token="test-token",
            agent=agent,
            kind="agent" if agent else kind,
        )
        app.dependency_overrides[current_principal] = lambda: principal
        return principal

    return switch


@pytest.fixture
async def client(app: FastAPI, as_user: AsUser) -> AsyncIterator[AsyncClient]:
    from vaght_api.platform.personas import ORG

    as_user()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Resana-Org": ORG, "Accept-Language": "fa"},
    ) as http:
        yield http


@pytest.fixture
async def anon(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """A guest: no token, no organisation."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers={"Accept-Language": "fa"}
    ) as http:
        yield http
