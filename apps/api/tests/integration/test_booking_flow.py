"""A guest books, moves and cancels; two guests cannot take the same time."""

import asyncio

import pytest
from httpx import AsyncClient

from vaght_api import clock
from vaght_api.platform.fake import FakePlatform

from .conftest import book, event_type, guest, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_the_page_shows_the_host_and_hides_the_places(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client)
    page = (await anon.get("/v1/public/pages/negar")).json()
    assert page["host"]["display_name"] == "نگار احمدی" and page["event_types"][0]["id"] == et["id"]
    public = page["event_types"][0]
    assert public["locations"] == [{"kind": "custom", "label": "لینک"}]  # no url before the booking
    assert "https://meet.example/negar" not in str(public)


async def test_free_times_follow_the_working_hours_in_the_guest_zone(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client)
    tehran = await slots(anon, et["id"])
    assert tehran[0]["local"] == "09:00" and tehran[-1]["local"] == "16:00"
    assert tehran[0]["start"] == "2026-10-03T05:30:00Z"
    berlin = await slots(anon, et["id"], tz="Europe/Berlin")  # CEST: 07:30 Berlin
    assert berlin[0]["local"] == "07:30" and berlin[0]["host_local"] == "09:00"
    toronto = await slots(anon, et["id"], tz="America/Toronto")  # EDT: 01:30
    assert toronto[0]["local"] == "01:30"


async def test_booking_confirms_and_sends_the_messages(
    client: AsyncClient, anon: AsyncClient, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[4]["start"]  # 10:00
    res = await book(anon, et["id"], start, answers={}, utm={"source": "instagram"})
    assert res.status_code == 201, res.text
    body = res.json()
    assert (
        body["status"] == "confirmed"
        and body["display"]["guest"] == "شنبه ۱۱ مهر ۱۴۰۵، ساعت ۱۰:۰۰ (تهران)"
    )
    assert body["location"]["url"] == "https://meet.example/negar"
    assert body["manage_url"].startswith("https://vaght.resana.ai/b/")
    assert len(body["reminders"]) == 2  # 24 hours and 1 hour before
    # the slot is gone for everybody else
    assert start not in [s["start"] for s in await slots(anon, et["id"])]


async def test_an_hundred_guests_race_for_one_time_and_exactly_one_wins(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[8]["start"]

    async def one(i: int):
        return await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": et["id"],
                "start": start,
                "guest": guest(f"مهمان {i}", f"0935{i:07d}"),
            },
            headers={"x-vaght-device": f"device-number-{i:04d}"},
        )

    results = await asyncio.gather(*(one(i) for i in range(100)))
    codes = sorted(r.status_code for r in results)
    assert codes.count(201) == 1, codes
    assert codes.count(409) == 99
    assert (
        results[codes.index(409) if False else [r.status_code for r in results].index(409)].json()[
            "code"
        ]
        == "slot_unavailable"
    )


async def test_reschedule_keeps_the_manage_link_and_cancel_frees_the_time(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client)
    times = await slots(anon, et["id"])
    first = (await book(anon, et["id"], times[0]["start"])).json()
    token = first["manage_url"].rsplit("/", 1)[-1]
    view = (await anon.get(f"/v1/public/bookings/{token}")).json()
    assert (
        view["status"] == "confirmed"
        and view["can_change"] is True
        and view["reschedules_left"] == 3
    )
    moved = await anon.post(
        f"/v1/public/bookings/{token}/reschedule", json={"start": times[8]["start"]}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["manage_url"].endswith(token)  # same link
    assert times[0]["start"] in [
        s["start"] for s in await slots(anon, et["id"])
    ]  # the old time is free again
    cancelled = await anon.post(
        f"/v1/public/bookings/{token}/cancel", json={"reason_code": "illness"}
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert times[8]["start"] in [s["start"] for s in await slots(anon, et["id"])]
    again = await anon.post(f"/v1/public/bookings/{token}/cancel", json={})
    assert again.status_code == 409


async def test_a_guest_cannot_change_a_booking_after_the_deadline(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client, self_service_cutoff_min=60 * 24 * 3)  # three days
    start = (await slots(anon, et["id"]))[0]["start"]
    token = (await book(anon, et["id"], start)).json()["manage_url"].rsplit("/", 1)[-1]
    res = await anon.post(f"/v1/public/bookings/{token}/cancel", json={"reason_code": "other"})
    assert res.status_code == 409 and res.json()["code"] == "self_service_cutoff"


async def test_events_carry_ids_and_the_external_ref_only(
    client: AsyncClient, anon: AsyncClient, app
) -> None:
    from sqlalchemy import select

    from vaght_api.db import system_session
    from vaght_api.models.platform import OutboxEvent

    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[2]["start"]
    res = await book(anon, et["id"], start)
    assert res.status_code == 201
    async with system_session(app.state.sessionmaker) as session:
        events = [
            __import__("json").loads(e.payload)
            for e in (
                await session.scalars(
                    select(OutboxEvent).where(OutboxEvent.topic == "vaght.booking")
                )
            ).all()
        ]
    created = next(e for e in events if e["type"] == "vaght.booking.created")
    assert set(created["data"]) == {
        "booking_id",
        "tenant_id",
        "event_type_id",
        "host_ids",
        "location_kind",
        "source",
        "external_ref",
        "guest_resana_user_id",
    }
    text = str(created)
    assert (
        "09351112233" not in text
        and "سامان" not in text
        and "meet.example" not in text
        and start not in text
    )
    _ = clock
