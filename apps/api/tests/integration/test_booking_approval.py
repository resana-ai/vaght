"""A meeting type that needs the host's yes: the guest is told, waits, and gets the answer."""

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.jobs import JobContext, attendance, reminders
from vaght_api.models.booking import Booking
from vaght_api.models.platform import OutboxEvent
from vaght_api.platform.fake import FakePlatform
from vaght_api.settings import get_settings

from .conftest import book, event_type, guest, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def ctx(app: FastAPI, platform: FakePlatform) -> JobContext:
    return JobContext(get_settings(), app.state.sessionmaker, platform)


async def asked(client: AsyncClient, anon: AsyncClient, nth: int = 8) -> dict[str, Any]:
    await onboard(client)
    et = await event_type(client, requires_approval=True)
    assert et["requires_approval"] is True
    assert (await anon.get("/v1/public/pages/negar")).json()["event_types"][0]["requires_approval"]
    start = (await slots(anon, et["id"]))[nth]["start"]
    res = await book(
        anon, et["id"], start, guest=guest(email="guest@example.com", channels=["email"])
    )
    assert res.status_code == 201, res.text
    return {**res.json(), "event_type_id": et["id"], "start": start}


async def test_a_request_waits_and_the_guest_hears_the_yes(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    item = await asked(client, anon)
    assert item["status"] == "pending_approval"
    assert "url" not in item["location"]  # the meeting link comes with the yes
    calendar_url = "/v1/public/bookings/" + item["manage_url"].rsplit("/", 1)[-1] + "/ics"
    waiting = (await anon.get(calendar_url)).text.splitlines()
    assert "STATUS:TENTATIVE" in waiting and "SEQUENCE:0" in waiting
    assert not any(line.startswith("LOCATION:") for line in waiting)
    # the time is held: nobody else can take it
    assert item["start"] not in [s["start"] for s in await slots(anon, item["event_type_id"])]
    second = await book(
        anon, item["event_type_id"], item["start"], guest=guest("دیگری", "09121110000")
    )
    assert second.status_code == 409 and second.json()["code"] == "slot_unavailable", second.text
    await reminders.job(ctx(app, platform))
    assert len(platform.messages) == 1 and "منتظر تأیید" in platform.messages[0]["body"]
    assert "meet.example" not in platform.messages[0]["body"]
    assert [n["kind"] for n in platform.notifications] == ["vaght.host_request"]

    path = f"/v1/bookings/{item['id']}"
    assert (await client.get(path)).json()["can_reassign"] is False
    assert (await client.post(f"{path}/approve")).json()["status"] == "confirmed"
    approved = (await anon.get(calendar_url)).text.splitlines()
    assert "STATUS:CONFIRMED" in approved and "SEQUENCE:1" in approved
    assert "LOCATION:https://meet.example/negar" in approved
    assert (await client.post(f"{path}/approve")).status_code == 409  # once only
    await reminders.job(ctx(app, platform))
    assert len(platform.messages) == 2 and "meet.example/negar" in platform.messages[1]["body"]
    history = (await client.get(path)).json()["history"]
    assert [h["type"] for h in history] == ["created", "approved"]


async def test_an_answer_before_the_notice_sends_one_message_only(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    item = await asked(client, anon)
    assert (await client.post(f"/v1/bookings/{item['id']}/approve")).status_code == 200
    await reminders.job(ctx(app, platform))
    assert len(platform.messages) == 1 and "ثبت شد" in platform.messages[0]["body"]


async def test_a_host_cannot_attest_before_approval_or_start(
    client: AsyncClient, anon: AsyncClient, app: FastAPI
) -> None:
    item = await asked(client, anon)
    path = f"/v1/bookings/{item['id']}"
    assert (await client.post(f"{path}/attended")).status_code == 409
    assert (await client.post(f"{path}/approve")).status_code == 200
    starts = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
    clock.travel(starts - clock.now() - timedelta(seconds=10))
    assert (await client.post(f"{path}/attended")).status_code == 409
    assert (await client.get(path)).json()["status"] == "confirmed"
    clock.travel(timedelta(seconds=11))
    assert (await client.post(f"{path}/attended")).json()["status"] == "completed"
    assert (await client.post(f"{path}/attended")).status_code == 409
    detail = (await client.get(path)).json()
    events = [h for h in detail["history"] if h["type"] == "completed"]
    assert len(events) == 1 and events[0]["actor"] == "host"
    async with system_session(app.state.sessionmaker) as session:
        booked = await session.get(Booking, item["id"])
        assert booked and booked.completed_at and starts <= booked.completed_at < booked.end_at


@pytest.mark.parametrize("attested", [False, True])
@pytest.mark.parametrize("after_cutoff", [False, True])
async def test_undo_no_show_preserves_one_completion(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, attested: bool, after_cutoff: bool
) -> None:
    item = await asked(client, anon)
    path = f"/v1/bookings/{item['id']}"
    assert (await client.post(f"{path}/approve")).status_code == 200
    starts = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
    clock.freeze(starts + timedelta(minutes=6))
    if attested:
        assert (await client.post(f"{path}/attended")).status_code == 200
    marked = await client.post(f"{path}/no-show", json={"party": "guest"})
    assert marked.json()["status"] == "no_show"
    clock.travel(timedelta(hours=5) if after_cutoff else timedelta(minutes=1))
    restored = await client.delete(f"{path}/no-show")
    completed = attested or after_cutoff
    assert restored.json()["status"] == ("completed" if completed else "confirmed")
    async with system_session(app.state.sessionmaker) as session:
        row = await session.get(Booking, item["id"])
        assert row is not None
        expected = starts + timedelta(minutes=6) if attested else clock.now()
        assert row.completed_at == (expected if completed else None)
        events = await session.scalars(
            select(OutboxEvent.payload).where(
                OutboxEvent.topic == "vaght.booking", OutboxEvent.key == row.id
            )
        )
        types = [json.loads(event)["type"] for event in events]
        assert types.count("vaght.booking.completed") == int(completed)
        assert types.count("vaght.booking.no_show") == 2


async def test_a_no_frees_the_time_and_tells_the_guest(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    item = await asked(client, anon)
    await reminders.job(ctx(app, platform))
    assert (await client.post(f"/v1/bookings/{item['id']}/reject")).json()["status"] == "cancelled"
    calendar_url = "/v1/public/bookings/" + item["manage_url"].rsplit("/", 1)[-1] + "/ics"
    declined = (await anon.get(calendar_url)).text.splitlines()
    assert "STATUS:CANCELLED" in declined and "SEQUENCE:2" in declined
    assert not any(line.startswith("LOCATION:") for line in declined)
    assert (await client.post(f"/v1/bookings/{item['id']}/reject")).status_code == 409
    for _ in range(2):  # the guest hears of the request once and of the decision once
        await reminders.job(ctx(app, platform))
    assert len(platform.messages) == 2 and "تأیید نشد" in platform.messages[1]["body"]
    assert item["start"] in [s["start"] for s in await slots(anon, item["event_type_id"])]


async def test_a_request_without_an_answer_is_closed_at_its_start(
    client: AsyncClient, anon: AsyncClient, app: FastAPI, platform: FakePlatform
) -> None:
    item = await asked(client, anon)
    begins = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
    clock.travel(begins - clock.now() - timedelta(minutes=30))
    await reminders.job(ctx(app, platform))
    assert not [m for m in platform.messages if "یادآوری" in m["body"]]  # nothing to remind of yet
    clock.travel(timedelta(minutes=31))
    assert (await client.post(f"/v1/bookings/{item['id']}/approve")).status_code == 409
    assert await attendance.job(ctx(app, platform)) == 1
    found = (await client.get(f"/v1/bookings/{item['id']}")).json()
    assert found["status"] == "cancelled"
    await reminders.job(ctx(app, platform))
    assert "تأیید نشد" in platform.messages[-1]["body"]
    assert platform.notifications[-1]["kind"] == "vaght.host_unanswered"


async def test_a_copy_keeps_the_rule_and_a_required_field_cannot_be_emptied(
    client: AsyncClient,
) -> None:
    await onboard(client)
    et = await event_type(client, requires_approval=True, privacy_note="فقط برای همین جلسه")
    copy = (await client.post(f"/v1/event-types/{et['id']}/duplicate")).json()
    assert copy["requires_approval"] is True and copy["privacy_note"] == "فقط برای همین جلسه"
    path = f"/v1/event-types/{et['id']}"
    match = {"If-Match": (await client.get(path)).headers["etag"]}
    for body in ({"title": None}, {"requires_approval": None}, {"durations": None}):
        assert (await client.patch(path, json=body, headers=match)).status_code == 422
    done = await client.patch(
        path, json={"requires_approval": False, "privacy_note": None}, headers=match
    )
    assert done.json()["requires_approval"] is False and done.json()["privacy_note"] is None


TOPIC = {"id": "topic", "label_fa": "موضوع", "type": "text", "required": True}
CITY = {"id": "city", "label_fa": "شهر", "type": "choice", "options": ["تهران", "شیراز"]}


async def test_a_changed_form_leaves_the_answers_of_earlier_bookings_alone(
    client: AsyncClient, anon: AsyncClient, app: FastAPI
) -> None:
    await onboard(client)
    et = await event_type(
        client,
        questions=[TOPIC, CITY],
        locations=[
            {"kind": "custom", "url": "https://meet.example/negar"},
            {"kind": "phone", "phone_by": "guest"},
        ],
    )
    free = await slots(anon, et["id"])
    said = {"topic": "قرارداد", "city": "شیراز"}
    booked = (await book(anon, et["id"], free[4]["start"], answers=said)).json()
    path = f"/v1/bookings/{booked['id']}"

    async def shown(where: str) -> dict[str, Any]:
        item = (await client.get(where)).json()
        assert item["questions_as_asked"] is True
        text = {q["id"]: q["label_fa"] for q in item["questions"]}
        return {text[k]: v for k, v in item["guest"]["answers"].items()}

    # the worst change: the same id now means something else, one is gone, a new one is required
    changed = [
        {"id": "city", "label_fa": "سابقه", "type": "text", "required": True},
        {"id": "extra", "label_fa": "بودجه", "type": "text", "required": True},
    ]
    kind = f"/v1/event-types/{et['id']}"
    match = {"If-Match": (await client.get(kind)).headers["etag"]}
    done = await client.patch(kind, json={"questions": changed}, headers=match)
    assert done.status_code == 200, done.text
    assert [place["kind"] for place in done.json()["locations"]] == ["custom", "phone"]
    assert await shown(path) == {"موضوع": "قرارداد", "شهر": "شیراز"}

    # the guest can still move the meeting: the new required question was never asked
    token = booked["manage_url"].rsplit("/", 1)[1]
    moved = await anon.post(
        f"/v1/public/bookings/{token}/reschedule", json={"start": free[10]["start"]}
    )
    assert moved.status_code in {200, 201}, moved.text
    assert await shown(f"/v1/bookings/{moved.json()['id']}") == {
        "موضوع": "قرارداد",
        "شهر": "شیراز",
    }


async def test_a_booking_from_before_the_repair_says_that_its_question_texts_are_of_today(
    client: AsyncClient, anon: AsyncClient, app: FastAPI
) -> None:
    await onboard(client)
    et = await event_type(client, questions=[TOPIC])
    start = (await slots(anon, et["id"]))[4]["start"]
    booked = (await book(anon, et["id"], start, answers={"topic": "قرارداد"})).json()
    async with system_session(app.state.sessionmaker) as session:
        row = await session.get(Booking, booked["id"])
        assert row is not None
        row.policy_snapshot = {"self_service_cutoff_min": 120}
    item = (await client.get(f"/v1/bookings/{booked['id']}")).json()
    assert item["questions_as_asked"] is False and item["guest"]["answers"] == {"topic": "قرارداد"}
