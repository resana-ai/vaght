"""Calendars through the in-process CalDAV stand-in: busy time shapes the offer, Vaght's own events
do not block themselves, a new external meeting over a booking is an alert (never a cancellation),
and a revoked connection stops the sync. Only start and end are ever read."""

import json
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.events.consumer import handle
from vaght_api.events.handlers import HANDLERS
from vaght_api.models.hosting import BusyInterval, CalendarLink, Notice
from vaght_api.platform.fake import FakePlatform
from vaght_common.cloudevents import dumps, make_event
from vaght_sync import loops

from .conftest import SAT, add_external, book, connect_test_calendar, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_external_busy_time_hides_slots_and_returns_when_it_goes(
    client: AsyncClient, anon: AsyncClient, sync
) -> None:
    await onboard(client)
    et = await event_type(client)
    link = await connect_test_calendar(client)
    before = [s["start"] for s in await slots(anon, et["id"])]
    event_id = await add_external(
        client, link["id"], "2026-10-03T07:00:00Z", "2026-10-03T08:00:00Z"
    )  # 10:30–11:30 Tehran
    assert (await client.post(f"/v1/calendars/{link['id']}/resync")).json()["busy_periods"] == 1
    during = [s["start"] for s in await slots(anon, et["id"])]
    assert (
        "2026-10-03T07:00:00Z" not in during
        and "2026-10-03T07:15:00Z" not in during
        and "2026-10-03T06:15:00Z" not in during
    )
    assert "2026-10-03T08:00:00Z" in during and len(during) < len(before)
    await client.delete(f"/v1/dev/test-calendar/{link['id']}/events/{event_id}")
    await client.post(f"/v1/calendars/{link['id']}/resync")
    assert [s["start"] for s in await slots(anon, et["id"])] == before


async def test_busy_intervals_have_no_column_for_a_title_or_attendee(app) -> None:
    from vaght_api.db import Base

    columns = {c.name for c in Base.metadata.tables["busy_intervals"].columns}
    assert columns == {"id", "tenant_id", "calendar_link_id", "during", "fetched_at"}


async def test_the_event_vaght_writes_is_not_its_own_conflict(
    client: AsyncClient, anon: AsyncClient, sync
) -> None:
    await onboard(client)
    et = await event_type(client)
    link = await connect_test_calendar(client, write_target=True)
    start = (await slots(anon, et["id"]))[4]["start"]
    booking = (await book(anon, et["id"], start)).json()
    assert await loops.process_writes(sync) == 1
    detail = (await client.get(f"/v1/bookings/{booking['id']}")).json()
    assert detail["calendar_write"] == "ok"
    events = (await client.get(f"/v1/dev/test-calendar/{link['id']}/events")).json()["items"]
    assert [e["created_by"] for e in events] == ["vaght"] and events[0]["summary"].startswith(
        "مشاوره — سامان"
    )
    await client.post(f"/v1/calendars/{link['id']}/resync")
    await loops.poll_calendars(sync)
    assert (await client.get("/v1/host/notices")).json()["items"] == []  # no conflict with itself
    # cancelling removes the event from the calendar
    token = booking["manage_url"].rsplit("/", 1)[-1]
    await anon.post(f"/v1/public/bookings/{token}/cancel", json={"reason_code": "other"})
    assert await loops.process_writes(sync) == 1
    assert (await client.get(f"/v1/dev/test-calendar/{link['id']}/events")).json()["items"] == []


async def test_a_new_external_meeting_over_a_booking_is_an_alert_not_a_cancellation(
    client: AsyncClient, anon: AsyncClient, sync
) -> None:
    await onboard(client)
    et = await event_type(client)
    link = await connect_test_calendar(client)
    start = (await slots(anon, et["id"]))[4]["start"]  # 10:00 Tehran
    booking = (await book(anon, et["id"], start)).json()
    await add_external(client, link["id"], "2026-10-03T06:45:00Z", "2026-10-03T07:45:00Z")
    await client.post(f"/v1/calendars/{link['id']}/resync")
    await loops.poll_calendars(sync)
    async with system_session(sync.sessionmaker) as session:
        await session.execute(
            __import__("sqlalchemy").update(CalendarLink).values(next_poll_at=clock.now())
        )
    await loops.poll_calendars(sync)
    notices = (await client.get("/v1/host/notices")).json()["items"]
    assert [n["kind"] for n in notices] == ["conflict"] and notices[0]["data"][
        "booking_id"
    ] == booking["id"]
    assert "جلسه‌ی خصوصی" not in json.dumps(
        notices, ensure_ascii=False
    )  # never the other meeting's title
    assert (await client.get(f"/v1/bookings/{booking['id']}")).json()["status"] == "confirmed"


async def test_a_revoked_connection_stops_the_sync_and_drops_the_cache(
    client: AsyncClient, anon: AsyncClient, sync, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    link = await connect_test_calendar(client)
    start = (await slots(anon, et["id"]))[4]["start"]
    booking = (await book(anon, et["id"], start)).json()
    await add_external(client, link["id"], "2026-10-03T08:00:00Z", "2026-10-03T09:00:00Z")
    await client.post(f"/v1/calendars/{link['id']}/resync")
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(CalendarLink, link["id"])
        row.connection_id = "con_gone"
    event = make_event(
        type="core.connection.revoked",
        source="core",
        subject="con_gone",
        data={"connection_id": "con_gone", "provider": "google"},
    )
    assert await handle(sync.sessionmaker, platform, HANDLERS, dumps(event))
    assert not await handle(sync.sessionmaker, platform, HANDLERS, dumps(event))  # idempotent
    async with system_session(sync.sessionmaker) as session:
        assert (await session.get(CalendarLink, link["id"])).status == "revoked"
        assert (await session.scalars(select(BusyInterval))).all() == []
        assert [n.kind for n in (await session.scalars(select(Notice))).all()] == [
            "calendar_revoked"
        ]
    assert (await client.get(f"/v1/bookings/{booking['id']}")).json()[
        "status"
    ] == "confirmed"  # bookings stay


async def test_a_provider_outage_follows_the_stale_policy(
    client: AsyncClient, anon: AsyncClient, sync, platform: FakePlatform, app
) -> None:
    await onboard(client)
    et = await event_type(client)
    link = await connect_test_calendar(client)
    start = (await slots(anon, et["id"]))[4]["start"]
    async with system_session(
        sync.sessionmaker
    ) as session:  # the calendar was last read 13 hours ago
        row = await session.get(CalendarLink, link["id"])
        row.last_synced_at = clock.now() - timedelta(hours=13)
    app.state.slot_cache.invalidate()  # the changed row bypassed the API
    stale = (
        await anon.get(
            f"/v1/public/event-types/{et['id']}/slots",
            params={"from": SAT, "to": SAT, "tz": "Asia/Tehran"},
        )
    ).json()
    assert stale["stale"] is True
    blocked = await client.patch(
        f"/v1/event-types/{et['id']}",
        json={"stale_calendar_policy": "block"},
        headers={"If-Match": '"1"'},
    )
    assert blocked.status_code == 200, blocked.text
    res = await book(anon, et["id"], start)
    assert res.status_code == 409 and res.json()["code"] == "calendar_stale"
    accepted = await client.patch(
        f"/v1/event-types/{et['id']}",
        json={"stale_calendar_policy": "accept"},
        headers={"If-Match": '"2"'},
    )
    assert accepted.status_code == 200
    assert (
        await book(anon, et["id"], start)
    ).status_code == 201  # booking goes ahead with the last busy data
