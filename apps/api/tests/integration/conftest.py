"""Helpers for the integration tests: onboard a host, make event types, book as a guest."""

import asyncio
from typing import Any

import asyncpg
import pytest
from httpx import AsyncClient

from vaght_api.platform.fake import FakePlatform
from vaght_api.platform.personas import KAVEH, LEILA, NEGAR, ORG, SAMAN

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _truncate(owner_url: str) -> None:
    connection = await asyncpg.connect(owner_url.replace("+asyncpg", ""))
    try:
        tables = await connection.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )
        names = ", ".join(f'"{row["tablename"]}"' for row in tables)
        await connection.execute(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
    finally:
        await connection.close()


@pytest.fixture(autouse=True)
def clean_database(database_urls: tuple[str, str]) -> None:
    """Every test starts from empty tables (the container is shared by the session)."""
    asyncio.run(_truncate(database_urls[0]))


SAT = "2026-10-03"  # a Saturday; "now" in the tests is Thursday 2026-10-01 09:30 Tehran


async def onboard(client: AsyncClient, username: str = "negar", **extra: Any) -> dict[str, Any]:
    res = await client.post(
        "/v1/host",
        json={
            "username": username,
            "display_name": "نگار احمدی",
            "time_zone": "Asia/Tehran",
            **extra,
        },
    )
    assert res.status_code == 201, res.text
    payload = res.json()
    assert isinstance(payload, dict)
    return payload


async def event_type(client: AsyncClient, slug: str = "consult", **extra: Any) -> dict[str, Any]:
    body = {
        "slug": slug,
        "title": "مشاوره",
        "durations": [60],
        "locations": [{"kind": "custom", "label": "لینک", "url": "https://meet.example/negar"}],
        "min_notice_min": 60,
        "buffer_after": 0,
        **extra,
    }
    res = await client.post("/v1/event-types", json=body)
    assert res.status_code == 201, res.text
    payload = res.json()
    assert isinstance(payload, dict)
    return payload


def guest(name: str = "سامان احمدی", phone: str = "09351112233", **extra: Any) -> dict[str, Any]:
    return {"name": name, "phone": phone, "time_zone": "Asia/Tehran", "locale": "fa", **extra}


async def slots(
    anon: AsyncClient, et_id: str, day: str = SAT, tz: str = "Asia/Tehran", **params: Any
) -> list[dict[str, Any]]:
    res = await anon.get(
        f"/v1/public/event-types/{et_id}/slots", params={"from": day, "to": day, "tz": tz, **params}
    )
    assert res.status_code == 200, res.text
    return [s for d in res.json()["days"] for s in d["slots"]]


async def book(anon: AsyncClient, et_id: str, start: str, **extra: Any) -> Any:
    return await anon.post(
        "/v1/public/bookings",
        json={"event_type_id": et_id, "start": start, "guest": guest(), **extra},
    )


@pytest.fixture
def team_platform(platform: FakePlatform) -> FakePlatform:
    return platform


__all__ = [
    "KAVEH",
    "LEILA",
    "NEGAR",
    "ORG",
    "SAMAN",
    "SAT",
    "book",
    "event_type",
    "guest",
    "onboard",
    "slots",
]


@pytest.fixture
def sync(app: Any) -> Any:
    """The sync worker's context over the app's own database, platform and gateway."""
    from vaght_api.settings import get_settings
    from vaght_sync.loops import Context

    return Context(get_settings(), app.state.sessionmaker, app.state.platform, app.state.gateway)


async def connect_test_calendar(
    client: AsyncClient, *, write_target: bool = False
) -> dict[str, Any]:
    res = await client.post(
        "/v1/calendars", json={"provider": "fake", "write_target": write_target}
    )
    assert res.status_code == 201, res.text
    payload = res.json()
    assert isinstance(payload, dict)
    return payload


async def add_external(client: AsyncClient, link_id: str, start: str, end: str) -> str:
    res = await client.post(
        f"/v1/dev/test-calendar/{link_id}/events",
        json={"start": start, "end": end, "summary": "جلسه‌ی خصوصی دیگر"},
    )
    assert res.status_code == 201, res.text
    return str(res.json()["id"])
