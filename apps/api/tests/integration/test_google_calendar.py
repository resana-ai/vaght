"""Vaght API, PostgreSQL, worker and calendar client with a simulated Core transport."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from pydantic import AnyHttpUrl

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.models.booking import EventType
from vaght_api.platform.http import HttpPlatform
from vaght_api.services import bookings
from vaght_api.settings import get_settings
from vaght_sync import loops

from .conftest import LEILA, NEGAR, ORG, book, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

RETURN_TO = "https://vaght.resana.ai/fa/app/calendars"
AUTH = "https://id.test/resana/calendar/google/connect/con_google"
MEET = "https://meet.google.com/abc-defg-hij"
GOOGLE = {
    "provider": "google",
    "scope_level": "events",
    "write_target": True,
    "return_to": RETURN_TO,
}


class Core:
    def __init__(self) -> None:
        self.status = "pending"
        self.owner = NEGAR
        self.scope = "events"
        self.requests: list[httpx.Request] = []
        self.authorize_url = AUTH
        self.meet = MEET
        self.oversized = False
        self.outage = False
        self.malformed_busy = False

    def route(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "service-token", "expires_in": 3600})
        assert req.headers["X-Resana-Org"] == ORG
        self.requests.append(req)
        path = req.url.path.removeprefix("/platform/v1")
        if path.startswith("/connections"):
            assert req.headers["Authorization"] == "Bearer test-token"
            if path == "/connections/con_google" and req.method == "DELETE":
                self.status = "revoked"
                return httpx.Response(204)
            assert path == "/connections"
            if self.oversized:
                return httpx.Response(200, json={"items": [], "secret": "secret-marker" * 100000})
            if req.method == "POST":
                return httpx.Response(
                    201,
                    json={
                        "id": "con_google",
                        "status": "pending",
                        "authorize_url": self.authorize_url,
                        "refresh_token": "secret-marker",
                    },
                )
            assert req.url.params["kind"] == "google_calendar"
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "con_google",
                            "status": self.status,
                            "personal": True,
                            "user_id": self.owner,
                            "provider": "google",
                            "kind": "google_calendar",
                            "scope_level": self.scope,
                            "display_name": "Calendar",
                        }
                    ]
                },
            )
        assert req.headers["Authorization"] == "Bearer service-token"
        assert self.status == "active"
        data = json.loads(req.content)
        assert data["connection_id"] == "con_google"
        assert data["user_id"] == NEGAR
        assert data["calendar_id"] == "primary"
        if path == "/connectors/google/free_busy":
            assert "Idempotency-Key" not in req.headers
            if self.malformed_busy:
                return httpx.Response(
                    200, json={"calendars": {"primary": {"errors": ["secret-marker"]}}}
                )
            return httpx.Response(
                200,
                json={
                    "calendars": {
                        "primary": {
                            "busy": [
                                {
                                    "start": "2026-10-03T07:00:00Z",
                                    "end": "2026-10-03T08:00:00Z",
                                    "summary": "secret-marker",
                                }
                            ]
                        }
                    }
                },
            )
        assert req.headers["Idempotency-Key"]
        if path == "/connectors/google/create_event":
            if self.outage:
                return httpx.Response(503, json={"detail": "secret-marker"})
            return httpx.Response(201, json={"event_id": "evt_google_one", "meet_link": self.meet})
        assert path == "/connectors/google/cancel_event"
        if "event_id" in data:
            assert data["event_id"] == "evt_google_one"
        else:
            assert (
                data["request_id"] and req.headers["Idempotency-Key"] == "del-" + data["request_id"]
            )
        return httpx.Response(200, json={"cancelled": True})


@pytest.fixture
async def google(platform, monkeypatch) -> AsyncIterator[Core]:
    settings = get_settings()
    monkeypatch.setattr(settings, "google_calendar", True)
    monkeypatch.setattr(settings, "platform_mode", "http")
    monkeypatch.setattr(settings, "platform_api_url", AnyHttpUrl("https://id.test/platform/v1"))
    monkeypatch.setattr(settings, "platform_token_url", AnyHttpUrl("https://id.test/oauth/token"))
    core = Core()
    upstream = HttpPlatform(settings, httpx.MockTransport(core.route))
    for name in ("hub_connections", "hub_connect", "hub_action", "hub_disconnect"):
        monkeypatch.setattr(platform, name, getattr(upstream, name))
    try:
        yield core
    finally:
        await upstream.aclose()


async def start(client, **overrides: Any) -> str:
    await onboard(client)
    response = await client.post("/v1/calendars", json={**GOOGLE, **overrides})
    assert response.status_code == 201, response.text
    assert "secret-marker" not in response.text
    body = response.json()
    assert body["status"] == "pending" and not body["write_target"]
    assert body["authorize_url"] == AUTH
    return "/v1/calendars/" + body["id"]


async def activate(client, google) -> str:
    path = await start(client)
    assert json.loads(google.requests[0].content) == {
        "provider": "google",
        "kind": "google_calendar",
        "return_to": RETURN_TO,
        "scopes": [
            "https://www.googleapis.com/auth/calendar.freebusy",
            "https://www.googleapis.com/auth/calendar.events.owned",
        ],
    }
    assert (await client.post(path + "/resync")).json()["status"] == "pending"
    google.status = "active"
    response = await client.post(path + "/resync")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "active" and body["write_target"]
    assert body["busy_periods"] == 1 and "secret-marker" not in response.text
    return path


async def meeting(client, anon) -> tuple[str, str]:
    et = await event_type(client, locations=[{"kind": "meet", "url": "https://malicious.example"}])
    times = [slot["start"] for slot in await slots(anon, et["id"])]
    assert "2026-10-03T07:00:00Z" not in times and "2026-10-03T08:00:00Z" in times
    res = await book(anon, et["id"], times[1])
    assert res.status_code == 201, res.text
    assert "malicious.example" not in res.text
    booking = res.json()
    assert booking["calendar_write"] == "pending"
    return booking["id"], booking["manage_url"].rsplit("/", 1)[1]


async def test_consent_busy_meet_worker_guest_and_cancellation(client, anon, sync, google) -> None:
    path = await activate(client, google)
    booking, token = await meeting(client, anon)
    assert await loops.process_writes(sync) == 1
    create = google.requests[-1]
    data = json.loads(create.content)
    assert data["meet"] and data["request_id"] and not data.get("attendees")
    assert token not in create.content.decode()
    guest_path = "/v1/public/bookings/" + token
    for res in (await client.get("/v1/bookings/" + booking), await anon.get(guest_path)):
        assert res.json()["calendar_write"] == "ok"
        assert res.json()["location"]["url"] == MEET
    ics = await anon.get(guest_path + "/ics")
    assert MEET in ics.text and token not in ics.text
    await anon.post(guest_path + "/cancel", json={"reason_code": "other"})
    assert await loops.process_writes(sync) == 1
    cancel = google.requests[-1]
    assert cancel.url.path.endswith("/cancel_event")
    assert create.headers["Idempotency-Key"] != cancel.headers["Idempotency-Key"]
    assert MEET not in (await anon.get(guest_path)).text
    assert (await client.delete(path)).status_code == 204 and google.status == "revoked"
    assert (await client.post(path + "/resync")).status_code == 409


async def test_consent_cannot_be_forged_or_upgraded(client, google) -> None:
    google.scope = "freebusy"
    path = await start(client, scope_level="freebusy", write_target=False)
    assert len(json.loads(google.requests[0].content)["scopes"]) == 1
    google.status = "active"
    assert (await client.post(path + "/resync")).json()["status"] == "active"
    for changes in ({"write_target": True}, {"scope_level": "events"}):
        assert (await client.patch(path, json=changes)).status_code == 409
    for extra in (
        {"connection_id": "con_forged"},
        {"calendar_ref": "someone"},
        {"return_to": RETURN_TO + "?next=https://evil.example"},
        {"scope_level": "freebusy"},
    ):
        assert (await client.post("/v1/calendars", json={**GOOGLE, **extra})).status_code == 422


async def test_foreign_connection_is_never_activated(client, google) -> None:
    path = await start(client)
    google.status = "active"
    google.owner = LEILA
    assert (await client.post(path + "/resync")).json()["status"] == "revoked"
    assert not any("connectors" in r.url.path for r in google.requests)


async def test_provider_injected_redirect_and_oversized_response_rejected(
    client, google, caplog
) -> None:
    await onboard(client)
    google.authorize_url = "https://evil.example/secret-marker"
    for oversized in (False, True):
        google.oversized = oversized
        result = await client.post("/v1/calendars", json=GOOGLE)
        assert result.status_code == 503
        assert "secret-marker" not in result.text and "secret-marker" not in caplog.text


async def test_cancel_before_writer_never_creates_meeting(client, anon, sync, google) -> None:
    await activate(client, google)
    _, token = await meeting(client, anon)
    await anon.post("/v1/public/bookings/" + token + "/cancel", json={"reason_code": "other"})
    await loops.process_writes(sync)
    assert not any("create_event" in r.url.path for r in google.requests)


async def test_untrusted_meet_url_never_reaches_guest(client, anon, sync, google) -> None:
    await activate(client, google)
    _, token = await meeting(client, anon)
    google.meet = MEET + "?secret-marker"
    await loops.process_writes(sync)
    guest = await anon.get("/v1/public/bookings/" + token)
    assert guest.json()["calendar_write"] == "pending" and "secret-marker" not in guest.text


async def test_failed_meet_creation_retries_same_key_and_recovers(
    client, anon, sync, google
) -> None:
    await activate(client, google)
    _, token = await meeting(client, anon)
    google.outage = True
    assert await loops.process_writes(sync) == 0
    first = google.requests[-1]
    path = "/v1/public/bookings/" + token
    guest = await anon.get(path)
    assert guest.json()["calendar_write"] == "pending" and "secret-marker" not in guest.text
    google.outage = False
    clock.travel(timedelta(minutes=10))
    assert await loops.process_writes(sync) == 1
    assert first.headers["Idempotency-Key"] == google.requests[-1].headers["Idempotency-Key"]
    assert first.content == google.requests[-1].content
    assert (await anon.get(path)).json()["location"]["url"] == MEET


async def test_malformed_response_keeps_busy_slots_and_scope_mismatch_is_refused(
    client, google
) -> None:
    path = await start(client)
    google.status = "active"
    google.scope = "freebusy"
    assert (await client.post(path + "/resync")).status_code == 409
    google.scope = "events"
    assert (await client.post(path + "/resync")).json()["busy_periods"] == 1
    google.malformed_busy = True
    await client.post(path + "/resync")
    status = await client.get(path + "/status")
    assert status.json()["busy_periods"] == 1 and status.json()["last_error"]
    assert "secret-marker" not in status.text


async def test_pending_approval_waits_until_approved(client, anon, google, sync) -> None:
    await activate(client, google)
    et = await event_type(client, locations=[{"kind": "meet"}])
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(EventType, et["id"])
        row.requires_approval = True
    start_at = (await slots(anon, et["id"]))[1]["start"]
    booking = (await book(anon, et["id"], start_at)).json()
    assert booking["status"] == "pending_approval" and await loops.process_writes(sync) == 0
    assert not any("create_event" in r.url.path for r in google.requests)
    result = await client.post("/v1/bookings/" + booking["id"] + "/approve")
    assert result.status_code == 200 and await loops.process_writes(sync) == 1
    assert (await client.get("/v1/bookings/" + booking["id"])).json()["location"]["url"] == MEET


async def test_unconfigured_calendar_and_meet_stay_disabled(client) -> None:
    await onboard(client)
    assert (await client.post("/v1/calendars", json=GOOGLE)).status_code == 409
    et = {
        "slug": "disabled",
        "title": "Disabled",
        "durations": [60],
        "locations": [{"kind": "meet"}],
    }
    assert (await client.post("/v1/event-types", json=et)).status_code == 409


async def test_jitsi_and_meet_have_separate_calendar_actions(
    client, anon, sync, google, monkeypatch
) -> None:
    """A Jitsi room stays the calendar location without creating a second Meet conference."""
    await activate(client, google)
    monkeypatch.setattr(sync.settings, "jitsi_base_url", "https://meet.example.test")
    et = await event_type(client, locations=[{"kind": "meet"}, {"kind": "jitsi"}])
    booking = (
        await book(
            anon, et["id"], (await slots(anon, et["id"]))[0]["start"], location_choice="jitsi"
        )
    ).json()
    room = booking["location"]["url"]
    assert room.startswith("https://meet.example.test/vaght-")
    assert await loops.process_writes(sync) == 1
    request = json.loads(google.requests[-1].content)
    assert request["meet"] is False and request["location"] == room
    path = "/v1/public/bookings/" + booking["manage_url"].rsplit("/", 1)[1]
    assert (await anon.get(path)).json()["location"]["url"] == room


async def test_cancel_while_meet_request_is_in_flight_removes_committed_event(
    client, anon, sync, google, monkeypatch
) -> None:
    await activate(client, google)
    _, token = await meeting(client, anon)
    path = "/v1/public/bookings/" + token
    started = asyncio.Event()
    retiring = asyncio.Event()
    release = asyncio.Event()
    original = sync.gateway.write_event
    original_cancel = bookings.cancel

    async def delayed(*args, **kwargs):
        started.set()
        await release.wait()
        return await original(*args, **kwargs)

    async def cancel(*args, **kwargs):
        retiring.set()
        return await original_cancel(*args, **kwargs)

    monkeypatch.setattr(sync.gateway, "write_event", delayed)
    monkeypatch.setattr(bookings, "cancel", cancel)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        writer = group.create_task(loops.process_writes(sync))
        await started.wait()
        guest = group.create_task(anon.post(path + "/cancel", json={"reason_code": "other"}))
        await retiring.wait()
        release.set()
    assert writer.result() == 1
    assert guest.result().status_code == 200
    assert await loops.process_writes(sync) == 1
    assert google.requests[-1].url.path.endswith("/cancel_event")
    assert MEET not in (await anon.get(path)).text


async def test_pending_consent_leaves_existing_write_target_until_synced(client, google) -> None:
    await onboard(client)
    original = await client.post("/v1/calendars", json={"provider": "fake", "write_target": True})
    assert original.status_code == 201
    current = "/v1/calendars/" + original.json()["id"] + "/status"
    response = await client.post("/v1/calendars", json=GOOGLE)
    path = "/v1/calendars/" + response.json()["id"] + "/resync"
    assert (await client.get(current)).json()["write_target"]
    google.status = "active"
    google.malformed_busy = True
    assert (await client.post(path)).json()["status"] == "pending"
    assert (await client.get(current)).json()["write_target"]
    google.malformed_busy = False
    assert (await client.post(path)).json()["write_target"]
    assert not (await client.get(current)).json()["write_target"]


async def test_cancel_after_lost_google_response_recovers_by_creation_key(
    client, anon, sync, google
) -> None:
    await activate(client, google)
    _, token = await meeting(client, anon)
    google.outage = True
    assert await loops.process_writes(sync) == 0
    key = google.requests[-1].headers["Idempotency-Key"]
    path = "/v1/public/bookings/" + token
    assert (await anon.post(path + "/cancel", json={"reason_code": "other"})).status_code == 200
    google.outage = False
    assert await loops.process_writes(sync) == 1
    delete = google.requests[-1]
    assert delete.url.path.endswith("/cancel_event")
    assert "event_id" not in json.loads(delete.content)
    assert json.loads(delete.content)["request_id"] == key
    clock.travel(timedelta(minutes=5))
    await loops.process_writes(sync)
    assert google.requests[-1] == delete


async def test_expired_grant_survives_reload_with_manual_meeting_recovery(
    client, anon, google
) -> None:
    path = await activate(client, google)
    verified = (await client.post(path + "/resync")).json()
    assert verified["check_result"] == "passed"
    google.status = "expired"
    expired = await client.post(path + "/resync")
    assert expired.status_code == 200
    assert expired.json()["check_result"] == "reconnect"
    assert not expired.json()["write_target"]
    assert google.requests[-1].url.path.endswith("/connections")
    assert (await client.get(path + "/status")).json()["busy_periods"] == 0
    links = await client.get("/v1/calendars")
    assert "con_google" not in links.text
    assert not any(row["provider"] == "google" for row in links.json()["items"])
    assert links.json()["google_reconnect"] == {
        "label": verified["label"],
        "last_synced_at": verified["last_synced_at"],
    }
    manual = "https://teams.microsoft.com/meet/1234567890"
    et = await event_type(client, locations=[{"kind": "teams", "url": manual}])
    assert manual not in (await anon.get("/v1/public/pages/negar")).text
    when = (await slots(anon, et["id"]))[0]["start"]
    confirmed = await book(anon, et["id"], when)
    assert confirmed.status_code == 201
    assert confirmed.json()["location"]["url"] == manual
    clock.travel(timedelta(minutes=1))
    google.status = "pending"
    replacement = await client.post("/v1/calendars", json=GOOGLE)
    assert replacement.status_code == 201
    google.status = "active"
    check = await client.post("/v1/calendars/" + replacement.json()["id"] + "/resync")
    assert check.json()["check_result"] == "passed" and check.json()["write_target"]
    assert not (await client.get("/v1/calendars")).json().get("google_reconnect")
    assert (await client.delete("/v1/calendars/" + replacement.json()["id"])).status_code == 204
    assert not (await client.get("/v1/calendars")).json().get("google_reconnect")


async def test_busy_check_failure_does_not_claim_success_or_drop_cached_times(
    client, google
) -> None:
    path = await activate(client, google)
    google.status = "unavailable"
    unknown = await client.post(path + "/resync")
    assert unknown.json()["check_result"] == "failed"
    assert unknown.json()["busy_periods"] == 1
    assert google.requests[-1].url.path.endswith("/connections")
    google.status = "active"
    google.malformed_busy = True
    failure = await client.post(path + "/resync")
    assert failure.json()["check_result"] == "failed"
    assert failure.json()["busy_periods"] == 1
    assert "secret-marker" not in failure.text
    google.malformed_busy = False
    assert (await client.post(path + "/resync")).json()["check_result"] == "passed"
