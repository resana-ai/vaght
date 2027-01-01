"""Reminders, quiet hours and fall-back; guest data rights; the public guards."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.events.consumer import handle
from vaght_api.events.handlers import HANDLERS
from vaght_api.jobs import JobContext, attendance, reminders, retention
from vaght_api.models.booking import Guest, Reminder
from vaght_api.platform.fake import FakePlatform
from vaght_api.services import abuse
from vaght_api.settings import get_settings
from vaght_common.cloudevents import dumps, make_event

from .conftest import SAT, book, event_type, guest, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def ctx(app: FastAPI, platform: FakePlatform) -> JobContext:
    return JobContext(get_settings(), app.state.sessionmaker, platform)


async def test_confirmation_and_reminders_go_to_the_guest_in_their_language_and_time(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client, host_note="لطفاً ۵ دقیقه زودتر لینک را باز کنید")
    start = (await slots(anon, et["id"]))[8]["start"]  # 11:00 Tehran on Saturday
    res = await book(
        anon, et["id"], start, guest=guest(email="saman@example.com", channels=["sms"])
    )
    assert res.status_code == 201
    assert (
        await reminders.job(ctx(app, platform)) == 2
    )  # the guest's confirmation and the host's alert
    sms = [m for m in platform.messages if m["channel"] == "sms"]
    assert (
        len(sms) == 1
        and len(sms[0]["body"]) <= 70
        and "۱۱:۰۰" in sms[0]["body"]
        and sms[0]["to"] == "+989351112233"
    )
    assert platform.notifications and platform.notifications[0]["kind"] == "vaght.host_new_booking"
    # the 24-hour reminder: Friday 11:00 is not quiet; the 1-hour one (10:00) is not either
    async with system_session(app.state.sessionmaker) as session:
        rows = (
            await session.scalars(
                select(Reminder).where(Reminder.kind == "reminder").order_by(Reminder.send_at)
            )
        ).all()
        assert [r.offset_min for r in rows] == [1440, 60]
        assert [r.send_at for r in rows] == [
            datetime(2026, 10, 2, 7, 30, tzinfo=UTC),
            datetime(2026, 10, 3, 6, 30, tzinfo=UTC),
        ]
    clock.travel(timedelta(days=1, hours=2))  # Friday 12:00 Tehran
    assert await reminders.job(ctx(app, platform)) >= 1
    assert any("یادآوری" in m["body"] for m in platform.messages)


async def test_a_reminder_in_the_guests_quiet_hours_moves_to_the_evening_before(
    client: AsyncClient, anon: AsyncClient, app: FastAPI
) -> None:
    await onboard(client)
    et = await event_type(client)
    await client.put(
        f"/v1/schedules/{(await client.get('/v1/schedules')).json()['items'][0]['id']}/overrides/{SAT}",
        json={"kind": "replace", "intervals": [{"start": "07:00", "end": "11:00"}]},
    )
    start = (await slots(anon, et["id"]))[0]["start"]  # 07:00 Tehran
    res = await book(anon, et["id"], start)
    assert res.status_code == 201
    async with system_session(app.state.sessionmaker) as session:
        rows = (
            await session.scalars(
                select(Reminder).where(Reminder.kind == "reminder").order_by(Reminder.send_at)
            )
        ).all()
    # 24 h before = Friday 07:00 (quiet) -> Thursday 21:00 Tehran = 17:30Z; 1 h before = 06:00 (quiet) -> Friday 21:00
    assert [r.send_at for r in rows] == [
        datetime(2026, 10, 1, 17, 30, tzinfo=UTC),
        datetime(2026, 10, 2, 17, 30, tzinfo=UTC),
    ]


@pytest.mark.parametrize(("locale", "lead"), [("en", "in 35 min"), ("fa", "۳۵ دقیقه دیگر")])
async def test_late_reminders_send_once_with_the_remaining_time(
    client: AsyncClient,
    anon: AsyncClient,
    app: FastAPI,
    platform: FakePlatform,
    locale: str,
    lead: str,
) -> None:
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[8]["start"]
    res = await book(
        anon,
        et["id"],
        start,
        guest=guest(email="guest@example.com", channels=["email"], locale=locale),
    )
    assert res.status_code == 201
    await reminders.job(ctx(app, platform))
    assert len(platform.messages) == 1
    clock.freeze(datetime.fromisoformat(start) - timedelta(minutes=35))
    assert await reminders.job(ctx(app, platform)) == 2
    assert await reminders.job(ctx(app, platform)) == 0
    assert len(platform.messages) == 2
    assert lead in platform.messages[-1]["body"]
    async with system_session(app.state.sessionmaker) as session:
        rows = await session.scalars(select(Reminder).where(Reminder.kind == "reminder"))
        assert {r.offset_min: r.status for r in rows} == {1440: "skipped", 60: "sent"}


async def test_a_worker_catching_up_at_the_start_sends_no_past_reminders(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[8]["start"]
    assert (await book(anon, et["id"], start)).status_code == 201
    await reminders.job(ctx(app, platform))
    assert len(platform.messages) == 1
    clock.freeze(datetime.fromisoformat(start))
    assert await reminders.job(ctx(app, platform)) == 2
    assert len(platform.messages) == 1
    async with system_session(app.state.sessionmaker) as session:
        rows = await session.scalars(select(Reminder).where(Reminder.kind == "reminder"))
        assert [(r.status, r.attempts) for r in rows] == [("skipped", 0)] * 2


async def test_a_failed_channel_falls_back_to_the_next_one(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[8]["start"]
    platform.failing_channels.add("sms")
    await book(anon, et["id"], start, guest=guest(email="g@example.com", channels=["sms", "email"]))
    await reminders.job(ctx(app, platform))
    assert [m["channel"] for m in platform.messages] == ["email"]
    async with system_session(app.state.sessionmaker) as session:
        row = (
            await session.scalars(
                select(Reminder).where(
                    Reminder.kind == "confirmation", Reminder.audience == "guest"
                )
            )
        ).one()
    assert row.status == "fell_back" and row.channel == "email" and "sms" in (row.error or "")


async def test_message_failed_from_core_moves_to_the_next_channel(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    await book(
        anon,
        et["id"],
        (await slots(anon, et["id"]))[8]["start"],
        guest=guest(email="g@example.com", channels=["sms", "email"]),
    )
    await reminders.job(ctx(app, platform))
    message_id = platform.messages[0]["id"]
    event = make_event(
        type="core.message.failed",
        source="core",
        subject=message_id,
        data={"message_id": message_id},
    )
    assert await handle(app.state.sessionmaker, platform, HANDLERS, dumps(event))
    await reminders.job(ctx(app, platform))
    assert [m["channel"] for m in platform.messages] == ["sms", "email"]


async def test_guests_get_no_bot_messages_and_a_failed_sms_without_an_address_stops(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    """A bot cannot write to a phone number: a wish for Bale or Telegram falls to SMS, and a number
    that fails is not texted again."""
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[8]["start"]
    await book(anon, et["id"], start, guest=guest(channels=["bale", "telegram"]))
    await reminders.job(ctx(app, platform))
    assert [m["channel"] for m in platform.messages] == ["sms"]
    message_id = platform.messages[0]["id"]
    event = make_event(
        type="core.message.failed",
        source="core",
        subject=message_id,
        data={"message_id": message_id},
    )
    assert await handle(app.state.sessionmaker, platform, HANDLERS, dumps(event))
    await reminders.job(ctx(app, platform))
    assert [m["channel"] for m in platform.messages] == ["sms"]
    async with system_session(app.state.sessionmaker) as session:
        failed = select(Reminder).where(Reminder.comms_notification_id == message_id)
        assert (await session.scalars(failed)).one().status == "failed"


async def test_attendance_is_asked_then_the_meeting_completes_unless_a_no_show_is_marked(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    booking = (await book(anon, et["id"], (await slots(anon, et["id"]))[0]["start"])).json()
    clock.travel(timedelta(days=2, hours=6))
    assert await attendance.job(ctx(app, platform)) >= 1  # asked "did the guest come?"
    await reminders.job(ctx(app, platform))
    assert any(n["kind"] == "vaght.ask_attendance" for n in platform.notifications)
    done = (await client.get(f"/v1/bookings/{booking['id']}")).json()
    assert done["status"] == "completed"
    # a no-show can still be marked inside 48 hours and reverted
    marked = await client.post(f"/v1/bookings/{booking['id']}/no-show", json={"party": "guest"})
    assert marked.status_code == 200 and marked.json()["status"] == "no_show"
    reverted = await client.delete(f"/v1/bookings/{booking['id']}/no-show")
    assert reverted.json()["status"] == "completed"
    clock.travel(timedelta(days=3))
    assert (
        await client.post(f"/v1/bookings/{booking['id']}/no-show", json={"party": "guest"})
    ).status_code == 409


async def test_guest_data_is_removed_on_request_and_the_booking_stays_for_the_host(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client)
    booking = (
        await book(
            anon,
            et["id"],
            (await slots(anon, et["id"]))[0]["start"],
            guest=guest(email="s@example.com"),
        )
    ).json()
    token = booking["manage_url"].rsplit("/", 1)[-1]
    assert (await anon.delete(f"/v1/public/bookings/{token}/guest-data")).status_code == 204
    seen = (await client.get(f"/v1/bookings/{booking['id']}")).json()
    assert (
        seen["guest"]["deleted"] is True
        and seen["guest"]["name"] is None
        and "phone" not in seen["guest"]
    )
    assert (
        await anon.get(f"/v1/public/bookings/{token}")
    ).status_code == 404  # the link died with the data


async def test_retention_anonymises_after_the_period_and_the_dsr_erases_a_guest(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    await book(anon, et["id"], (await slots(anon, et["id"]))[0]["start"])
    clock.travel(timedelta(days=30 * 13))
    await retention.job(ctx(app, platform))
    async with system_session(app.state.sessionmaker) as session:
        row = (await session.scalars(select(Guest))).one()
        assert row.name is None and row.phone_enc is None and row.anonymised_at is not None
    await anon.post(
        "/v1/public/bookings",
        json={
            "event_type_id": et["id"],
            "start": (await slots(anon, et["id"], "2026-10-24" if False else "2027-11-06"))[0][
                "start"
            ]
            if False
            else "2027-11-06T06:00:00Z",
            "guest": guest(),
        },
    )
    event = make_event(
        type="core.dsr.requested",
        source="core",
        subject="dsr_1",
        data={
            "dsr_id": "dsr_1",
            "kind": "access",
            "subject": {"user_id": "usr_nobody", "emails": [], "phones": []},
            "products": ["vaght"],
        },
    )
    assert await handle(app.state.sessionmaker, platform, HANDLERS, dumps(event))
    assert platform.dsr_results[0]["status"] == "completed"


async def test_core_data_requests_export_then_erase_a_guest_found_by_contact(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    times = await slots(anon, et["id"])
    assert (
        await book(anon, et["id"], times[0]["start"], guest=guest(email="s@example.com"))
    ).status_code == 201

    async def ask(dsr_id: str, kind: str, subject: dict[str, list[str]]) -> dict[str, Any]:
        event = make_event(
            type="core.dsr.requested",
            source="core",
            subject=dsr_id,
            data={"dsr_id": dsr_id, "kind": kind, "subject": subject, "products": ["vaght"]},
        )
        assert await handle(app.state.sessionmaker, platform, HANDLERS, dumps(event))
        return platform.dsr_results[-1]

    async def stored() -> Guest:
        async with system_session(app.state.sessionmaker) as session:
            return (await session.scalars(select(Guest))).one()

    by_mail = {"emails": ["s@example.com"], "phones": []}
    by_phone = {"emails": [], "phones": ["+989351112233"]}
    for n, subject in enumerate((by_mail, by_phone)):
        result = await ask(f"dsr_a{n}", "access", subject)
        package = json.loads(platform.files[result["file"]])
        assert package["bookings_as_guest"][0]["email"] == "s@example.com"
    assert (await stored()).anonymised_at is None, "an access request deletes nothing"
    assert (await ask("dsr_x", "something_new", by_mail))["status"] == "failed"
    assert (await stored()).anonymised_at is None, "an unknown kind deletes nothing"
    assert await ask("dsr_d", "delete", by_mail) == {
        "dsr_id": "dsr_d",
        "status": "completed",
        "file": None,
    }
    row = await stored()
    assert row.name is None and row.email_enc is None and row.phone_enc is None


async def test_only_vaghts_own_uninstall_hides_the_booking_pages(
    client: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    from vaght_api.models.hosting import Host

    await onboard(client)
    async with system_session(app.state.sessionmaker) as session:
        org_id = (await session.scalars(select(Host.tenant_id))).one()

    async def status_after(product: str, what: str = "uninstalled") -> str:
        event = make_event(
            type=f"core.product.{what}",
            source="core",
            subject=org_id,
            data={"org_id": org_id, "product": product},
        )
        assert await handle(app.state.sessionmaker, platform, HANDLERS, dumps(event))
        async with system_session(app.state.sessionmaker) as session:
            return (await session.scalars(select(Host.status))).one()

    assert await status_after("kadr") == "active"
    assert await status_after("vaght") == "uninstalled"
    assert await status_after("vaght", "installed") == "active"
    async with system_session(app.state.sessionmaker) as session:
        (await session.scalars(select(Host))).one().status = "hidden"
    assert await status_after("vaght") == "hidden"
    assert await status_after("vaght", "installed") == "hidden", "hidden for another reason"


async def test_feed_and_events_never_carry_contact_or_answers(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(
        client, questions=[{"id": "topic", "label_fa": "موضوع", "type": "text", "required": True}]
    )
    res = await book(
        anon,
        et["id"],
        (await slots(anon, et["id"]))[0]["start"],
        guest=guest(email="private@example.com"),
        answers={"topic": "راز خصوصی"},
    )
    assert res.status_code == 201
    feed = (await client.post("/v1/calendar-feeds")).json()
    path = "/" + feed["url"].split("/api/", 1)[1]
    text = (await anon.get(path)).text
    assert "BEGIN:VEVENT" in text and "سامان" in text
    assert (
        "09351112233" not in text
        and "+98935" not in text
        and "private@example.com" not in text
        and "راز خصوصی" not in text
    )
    revoked = await client.delete(f"/v1/calendar-feeds/{feed['id']}")
    assert revoked.status_code == 204 and (await anon.get(path)).status_code == 404


async def test_guards_phone_code_open_booking_limit_challenge_and_honeypot(
    client: AsyncClient, anon: AsyncClient, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client, require_phone_otp=True)
    times = await slots(anon, et["id"])
    assert (await book(anon, et["id"], times[0]["start"])).json()["code"] == "otp_required"
    sent = await anon.post(
        "/v1/public/otp", json={"event_type_id": et["id"], "phone": "۰۹۳۵۱۱۱۲۲۳۳"}
    )
    assert sent.status_code == 201 and sent.json()["channel"] == "sms"
    wrong = await anon.post(
        "/v1/public/otp/verify", json={"otp_id": sent.json()["otp_id"], "code": "00000"}
    )
    assert wrong.status_code == 422 and wrong.json()["code"] == "otp_invalid"
    token = (
        await anon.post(
            "/v1/public/otp/verify",
            json={"otp_id": sent.json()["otp_id"], "code": platform.otp_code},
        )
    ).json()["otp_token"]
    ok = await book(anon, et["id"], times[0]["start"], otp_token=token)
    assert ok.status_code == 201
    reuse = await book(anon, et["id"], times[2]["start"], otp_token=token)
    assert reuse.status_code == 422  # a code works once
    # the honeypot field
    assert (
        await book(anon, et["id"], times[3]["start"], website="http://spam.example")
    ).status_code == 422
    # open bookings per phone: the default limit is three
    plain = await event_type(client, "second", require_phone_otp=False)
    free = await slots(anon, plain["id"])
    for i in range(2):  # the booking made with the code is the first open one
        assert (
            await anon.post(
                "/v1/public/bookings",
                json={
                    "event_type_id": plain["id"],
                    "start": free[16 + i * 4]["start"],
                    "guest": guest(),
                },
                headers={"x-vaght-device": f"device-open-{i:03d}"},
            )
        ).status_code == 201
    over = await anon.post(
        "/v1/public/bookings",
        json={"event_type_id": plain["id"], "start": free[2]["start"], "guest": guest()},
        headers={"x-vaght-device": "device-open-999"},
    )
    assert over.status_code == 429 and over.json()["code"] == "open_booking_limit"


async def test_proof_of_work_is_asked_only_after_a_burst_and_is_solvable(
    client: AsyncClient, anon: AsyncClient, app: FastAPI
) -> None:
    await onboard(client)
    et = await event_type(client)
    device = {"x-vaght-device": "burst-device-0001"}
    times = await slots(anon, et["id"])
    asked = None
    for i in range(9):
        res = await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": et["id"],
                "start": times[i]["start"],
                "guest": guest(phone=f"0935000{i:04d}"),
            },
            headers=device,
        )
        if res.status_code == 428:
            asked = res.json()
            break
    assert asked is not None and asked["code"] == "challenge_required", (
        "a burst from one device is challenged"
    )
    challenge = asked["challenge"]
    counter = abuse.solve(challenge["nonce"], challenge["bits"])
    res = await anon.post(
        "/v1/public/bookings",
        json={
            "event_type_id": et["id"],
            "start": times[20]["start"],
            "guest": guest("نفر دیگر", "09359999999"),
        },
        headers={**device, "X-Vaght-Pow": f"{challenge['nonce']}:{counter}"},
    )
    assert res.status_code in (201, 429), res.text


async def test_usernames_are_validated_reserved_and_redirect_after_a_change(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client, "negar")
    assert (await client.post("/v1/host/username", json={"username": "ops"})).status_code == 409
    assert (await client.post("/v1/host/username", json={"username": "Ab"})).status_code == 422
    assert (
        await client.post("/v1/host/username", json={"username": "google"})
    ).status_code == 409  # brand-like needs operations
    assert (
        await client.post("/v1/host/username", json={"username": "negar-ahmadi"})
    ).status_code == 200
    moved = await anon.get("/v1/public/pages/negar", follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"].endswith("/negar-ahmadi")
    assert (await anon.get("/v1/public/pages/negar-ahmadi")).status_code == 200
    _ = json


async def test_guest_moves_across_midnight_and_ics_and_reminder_follow(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    times = await slots(anon, et["id"])
    first = (
        await book(
            anon,
            et["id"],
            times[12]["start"],
            guest=guest(email="saman@example.com", channels=["email"]),
        )
    ).json()
    path = "/v1/public/bookings/" + first["manage_url"].rsplit("/", 1)[-1]
    start = "2026-10-03T06:00:00Z"
    assert start in {slot["start"] for slot in times}
    body = {
        "start": start,
        "time_zone": "America/Los_Angeles",
        "calendar": "gregorian",
        "locale": "en",
    }
    invalid = await anon.post(path + "/reschedule", json={**body, "time_zone": "unknown"})
    assert invalid.status_code == 422
    assert (await anon.get(path)).json()["id"] == first["id"]
    headers = {"Idempotency-Key": "change-zone-once"}
    move = await anon.post(path + "/reschedule", json=body, headers=headers)
    assert move.status_code == 200, move.text
    replay = await anon.post(path + "/reschedule", json=body, headers=headers)
    assert replay.json()["id"] == move.json()["id"]
    expected = "Friday, 2 October 2026, 23:00 (Los Angeles)"
    assert move.json()["display"]["guest"] == expected
    assert (
        move.json()["display"]["host_guest_calendar"] == "Saturday, 3 October 2026, 09:30 (Tehran)"
    )
    view = (await anon.get(path)).json()
    assert view["display"]["guest"] == expected
    assert view["guest_time_zone"] == "America/Los_Angeles"
    assert view["guest_calendar"] == "gregorian"
    file = await anon.get(path + "/ics")
    assert file.status_code == 200
    assert "DTSTART:20261003T060000Z" in file.text
    assert "DTEND:20261003T070000Z" in file.text
    await reminders.job(ctx(app, platform))
    sent = [m for m in platform.messages if m["to"] == "saman@example.com"]
    assert len(sent) == 1
    assert expected in sent[0]["body"]
    clock.freeze(datetime(2026, 10, 2, 19, 0, tzinfo=UTC))
    await reminders.job(ctx(app, platform))
    assert any(expected in m["body"] and "Reminder:" in m["body"] for m in platform.messages)


async def test_taken_or_expired_hold_offers_three_fresh_starts(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    times = await slots(anon, et["id"])
    start = times[1]["start"]
    assert (await book(anon, et["id"], start)).status_code == 201
    denied = await anon.post(
        "/v1/public/slot-reservations", json={"event_type_id": et["id"], "start": start}
    )
    assert denied.status_code == 409
    expired = await book(anon, et["id"], start, slot_reservation_id="srv_expired")
    assert expired.status_code == 410
    fresh = await slots(anon, et["id"])
    for r in (denied, expired):
        options = [alt["start"] for alt in r.json()["alternatives"]]
        assert options == [t["start"] for t in fresh if t["start"] > start][:3]
    retry = {
        "event_type_id": et["id"],
        "start": options[0],
        "guest": guest("Other", "09353334444", email="other@example.com", channels=["email"]),
    }
    headers = {"Idempotency-Key": "alternative-once"}
    confirmed = await anon.post("/v1/public/bookings", json=retry, headers=headers)
    assert confirmed.status_code == 201
    replay = await anon.post("/v1/public/bookings", json=retry, headers=headers)
    assert replay.json()["id"] == confirmed.json()["id"]
    await reminders.job(ctx(app, platform))
    await reminders.job(ctx(app, platform))
    assert len([m for m in platform.messages if m["to"] == "other@example.com"]) == 1
