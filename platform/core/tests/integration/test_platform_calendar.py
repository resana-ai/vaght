"""The calendar connector and working hours, ported from Kadr's platform tests: events send
invitations, updates and cancellations by e-mail (with a text/calendar part), free/busy reflects
events, working hours and time off, and a person's private feed serves iCalendar."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from stack import Stack, User, csrf_of

WEEK = {
    "sat": [["09:00", "17:00"]],
    "sun": [["09:00", "17:00"]],
    "mon": [["09:00", "12:00"], ["13:00", "17:00"]],
    "tue": [["09:00", "17:00"]],
    "wed": [["09:00", "17:00"]],
    "thu": [],
    "fri": [],
}


async def call(http: User, action: str, body: dict[str, Any]) -> httpx.Response:
    return await http.post(
        f"/platform/v1/connectors/calendar/{action}",
        json=body,
        headers={"Idempotency-Key": secrets.token_hex(8)},
    )


def slot(days: int, hour: int, minutes: int = 45) -> tuple[str, str]:
    start = (datetime.now(UTC) + timedelta(days=days)).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )
    return start.isoformat(), (start + timedelta(minutes=minutes)).isoformat()


async def test_events_send_invites_updates_and_cancellations(stack: Stack) -> None:
    sara = stack.people["sara"]
    maryam = stack.people["maryam"]
    start, end = slot(9, 7)
    http = await stack.as_service("kadr", stack.org)
    before = len(await stack.mail_to(maryam.email))
    res = await call(
        http,
        "create_event",
        {
            "title": "Technical interview",
            "start": start,
            "end": end,
            "attendee_user_ids": [stack.uid("sara"), stack.uid("maryam")],
            "location": "https://meet.example.com/calendar-test",
            "description": "Bring the take-home notes.",
            "source_ref": f"int_{secrets.token_hex(4)}",
        },
    )
    assert res.status_code == 200, res.text
    event = res.json()
    assert event["status"] == "confirmed"
    invite = await stack.wait_mail(maryam.email, after=before)
    assert any(part.get_content_type() == "text/calendar" for part in invite.message.walk())

    later_start, later_end = slot(9, 9)
    before = len(await stack.mail_to(maryam.email))
    res = await call(
        http,
        "update_event",
        {
            "event_id": event["event_id"],
            "start": later_start,
            "end": later_end,
            "title": "Panel interview",
        },
    )
    assert res.status_code == 200, res.text
    update = await stack.wait_mail(maryam.email, after=before)
    assert "Panel interview" in update.subject

    busy = await http.post(
        "/platform/v1/connectors/calendar/free_busy",
        json={
            "user_ids": [stack.uid("maryam")],
            "from": (datetime.now(UTC) + timedelta(days=8)).isoformat(),
            "to": (datetime.now(UTC) + timedelta(days=11)).isoformat(),
        },
    )
    assert busy.status_code == 200, busy.text
    spans = busy.json()["busy"][stack.uid("maryam")]
    assert any(s["start"][:13] == later_start[:13] for s in spans)

    before = len(await stack.mail_to(sara.email))
    res = await call(http, "cancel_event", {"event_id": event["event_id"]})
    assert res.json() == {"cancelled": True}
    assert (await call(http, "cancel_event", {"event_id": event["event_id"]})).status_code == 200
    cancelled = await stack.wait_mail(sara.email, after=before)
    assert "cancel" in cancelled.subject.lower()

    bad = await call(http, "create_event", {"title": "x", "start": end, "end": start})
    assert bad.status_code == 422
    naive = await call(
        http,
        "create_event",
        {"title": "x", "start": "2030-01-01T10:00", "end": "2030-01-01T11:00"},
    )
    assert naive.status_code == 422
    long = await call(
        http,
        "create_event",
        {
            "title": "x",
            "start": start,
            "end": (datetime.fromisoformat(start) + timedelta(hours=13)).isoformat(),
        },
    )
    assert long.status_code == 422
    assert (await call(http, "update_event", {"event_id": "evt_missing"})).status_code == 404
    assert (await call(http, "teleport", {})).status_code == 404
    res = await http.post(
        "/platform/v1/connectors/divar/post",
        json={},
        headers={"Idempotency-Key": secrets.token_hex(8)},
    )
    assert res.status_code == 404


async def test_working_hours_time_off_and_feeds(stack: Stack) -> None:
    reza = await stack.as_account("reza")
    res = await reza.put(
        "/platform/v1/calendar/availability", json={"timezone": "Asia/Tehran", "weekly": WEEK}
    )
    assert res.status_code == 200, res.text
    assert res.json()["weekly"]["mon"] == WEEK["mon"]
    mine = (await reza.get("/platform/v1/calendar/availability")).json()
    assert mine["timezone"] == "Asia/Tehran"
    bad = await reza.put(
        "/platform/v1/calendar/availability",
        json={"timezone": "Asia/Tehran", "weekly": {"mon": [["17:00", "09:00"]]}},
    )
    assert bad.status_code == 422

    person = stack.people["reza"]
    page = await person.browser.get("/account/calendar")
    assert page.status_code == 200
    token = csrf_of(page.text)
    form = {"csrf": token, "timezone": "Asia/Tehran"}
    for day in WEEK:
        if WEEK[day]:
            form |= {f"{day}_on": "on", f"{day}_from": "08:30", f"{day}_to": "16:30"}
    res = await person.browser.post("/account/calendar", data=form)
    assert res.status_code == 303
    off = datetime.now(UTC) + timedelta(days=20)
    res = await person.browser.post(
        "/account/calendar/time-off",
        data={
            "csrf": token,
            "start": off.strftime("%Y-%m-%dT09:00"),
            "end": off.strftime("%Y-%m-%dT17:00"),
            "note": "Conference",
        },
    )
    assert res.status_code == 303
    saved = (await reza.get("/platform/v1/calendar/availability")).json()
    assert saved["weekly"]["sun"] == [["08:30", "16:30"]]
    assert saved["time_off"][-1]["note"] == "Conference"

    http = await stack.as_service("kadr", stack.org)
    busy = await http.post(
        "/platform/v1/connectors/calendar/free_busy",
        json={
            "user_ids": [stack.uid("reza")],
            "from": (off - timedelta(days=1)).isoformat(),
            "to": (off + timedelta(days=1)).isoformat(),
            "include_off_hours": True,
        },
    )
    kinds = {s.get("kind") for s in busy.json()["busy"][stack.uid("reza")]}
    assert {"off_hours", "time_off"} <= kinds

    res = await person.browser.post(
        f"/account/calendar/time-off/{len(saved['time_off']) - 1}/delete", data={"csrf": token}
    )
    assert res.status_code == 303
    left = (await reza.get("/platform/v1/calendar/availability")).json()["time_off"]
    assert left == saved["time_off"][:-1]

    res = await person.browser.post("/account/calendar/feed", data={"csrf": token})
    assert res.status_code == 303
    feed = res.headers["location"].split("feed=")[1]
    page = await person.browser.get(f"/account/calendar?feed={feed}")
    assert f"/calendar/feeds/{feed}.ics" in page.text
    async with httpx.AsyncClient(base_url=stack.url) as anonymous:
        ics = await anonymous.get(f"/calendar/feeds/{feed}.ics")
        assert ics.status_code == 200
        assert ics.text.startswith("BEGIN:VCALENDAR")
        assert "X-WR-CALNAME" in ics.text
        assert (await anonymous.get("/calendar/feeds/not-a-real-token.ics")).status_code == 404
