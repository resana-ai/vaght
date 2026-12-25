"""Exercise a real booking transaction and worker with Core's HTTP boundary scripted."""

import json
from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
from pydantic import AnyHttpUrl

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.models.booking import EventType
from vaght_api.platform.http import HttpPlatform
from vaght_api.settings import get_settings
from vaght_sync import loops

from .conftest import NEGAR, ORG, book, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
LOCATION = {"kind": "zoom_managed"}
URL = "https://us02web.zoom.us/j/10000000001?pwd=temporary-secret"


class Zoom:
    def __init__(self) -> None:
        self.enabled = True
        self.join_url = URL
        self.outage = False
        self.operations: list[tuple[str, dict[str, str]]] = []

    def route(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "short-lived", "expires_in": 3600})
        assert request.headers["X-Resana-Org"] == ORG
        assert request.headers["Authorization"] == "Bearer short-lived"
        assert request.url.path.startswith("/platform/v1/connectors/zoom/")
        op = request.url.path.rsplit("/", 1)[1]
        payload = json.loads(request.content)
        assert payload["user_id"] == NEGAR
        if op == "availability":
            assert set(payload) == {"user_id"}
            assert "Idempotency-Key" not in request.headers
            return httpx.Response(200, json={"enabled": self.enabled})
        self.operations.append((op, payload))
        if op == "create_meeting":
            assert set(payload) == {"user_id", "request_id", "start", "end"}
            assert request.headers["Idempotency-Key"] == payload["request_id"]
            assert payload["start"] < payload["end"]
        else:
            assert op == "cancel_meeting"
            assert set(payload) <= {"user_id", "request_id", "meeting_id"}
            assert request.headers["Idempotency-Key"] == "del-" + payload["request_id"]
        if self.outage:
            return httpx.Response(503, json={"detail": "secret-upstream-marker"})
        if op == "cancel_meeting":
            return httpx.Response(200, json={"cancelled": True})
        return httpx.Response(
            200,
            json={
                "meeting_id": "10000000001",
                "join_url": self.join_url,
                "start_url": "host-only-secret",
            },
        )


@pytest.fixture
async def zoom(platform, monkeypatch) -> AsyncIterator[Zoom]:
    settings = get_settings()
    monkeypatch.setattr(settings, "zoom_managed_enabled", True)
    monkeypatch.setattr(settings, "platform_mode", "http")
    monkeypatch.setattr(settings, "platform_api_url", AnyHttpUrl("https://id.test/platform/v1"))
    monkeypatch.setattr(settings, "platform_token_url", AnyHttpUrl("https://id.test/oauth/token"))
    service = Zoom()
    http = HttpPlatform(settings, httpx.MockTransport(service.route))
    monkeypatch.setattr(platform, "hub_action", http.hub_action)
    try:
        yield service
    finally:
        await http.aclose()


async def test_default_off(client) -> None:
    await onboard(client)
    assert not (await client.get("/v1/me")).json()["providers"]["zoom_managed"]
    body = {"title": "Zoom meeting", "slug": "video", "durations": [45], "locations": [LOCATION]}
    assert (await client.post("/v1/event-types", json=body)).status_code == 409


async def test_enrollment_required_checks_and_deferred_approval(client, anon, zoom, sync) -> None:
    await onboard(client)
    assert (await client.get("/v1/me")).json()["providers"]["zoom_managed"]
    body = {
        "title": "Zoom meeting",
        "slug": "video",
        "durations": [45],
        "locations": [{**LOCATION, "url": URL}],
    }
    assert (await client.post("/v1/event-types", json=body)).status_code == 422
    et = await event_type(client, locations=[LOCATION])
    times = await slots(anon, et["id"])
    zoom.enabled = False
    assert not (await client.get("/v1/me")).json()["providers"]["zoom_managed"]
    assert (await book(anon, et["id"], times[0]["start"])).status_code == 409
    zoom.enabled = True
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(EventType, et["id"])
        row.requires_approval = True
    item = (await book(anon, et["id"], times[1]["start"])).json()
    assert item["status"] == "pending_approval"
    assert not item["location"].get("url") and await loops.process_writes(sync) == 0
    assert not zoom.operations
    assert (await client.post("/v1/bookings/" + item["id"] + "/approve")).status_code == 200
    assert await loops.process_writes(sync) == 1
    assert len(zoom.operations) == 1


async def test_zoom_retry_move_cancel_and_private_details(
    client, anon, zoom, sync, monkeypatch
) -> None:
    await onboard(client)
    et = await event_type(client, locations=[LOCATION])
    times = await slots(anon, et["id"])
    booked = (await book(anon, et["id"], times[0]["start"])).json()
    path = "/v1/public/bookings/" + booked["manage_url"].rsplit("/", 1)[1]
    assert booked["calendar_write"] == "pending" and not booked["location"].get("url")
    zoom.join_url = "https://malicious.example/j/10000000001"
    assert await loops.process_writes(sync) == 0
    assert "malicious" not in (await anon.get(path)).text
    zoom.join_url = URL
    clock.travel(timedelta(minutes=5))
    assert await loops.process_writes(sync) == 1
    assert zoom.operations[0] == zoom.operations[1]
    for response in (await anon.get(path), await client.get("/v1/bookings/" + booked["id"])):
        assert response.json()["location"]["url"] == URL
        assert response.json()["calendar_write"] == "ok"
        assert "host-only-secret" not in response.text
    assert URL not in (await anon.get("/v1/public/pages/negar")).text
    moved = (await anon.post(path + "/reschedule", json={"start": times[9]["start"]})).json()
    assert moved["calendar_write"] == "pending" and not moved["location"].get("url")
    assert URL not in (await client.get("/v1/bookings/" + booked["id"])).text
    zoom.join_url = URL.replace("temporary-secret", "second")
    assert await loops.process_writes(sync) == 2
    cancel = next(data for op, data in zoom.operations if op == "cancel_meeting")
    assert (
        cancel["request_id"] == zoom.operations[0][1]["request_id"]
        and cancel["meeting_id"] == "10000000001"
    )
    creates = [data for op, data in zoom.operations if op == "create_meeting"]
    assert creates[-1]["request_id"] != creates[0]["request_id"]
    assert (await anon.get(path)).json()["location"]["url"] == zoom.join_url
    monkeypatch.setattr(sync.settings, "zoom_managed_enabled", False)
    assert (await anon.post(path + "/cancel", json={"reason_code": "other"})).status_code == 200
    assert "zoom.us" not in (await anon.get(path)).text
    zoom.outage = True
    assert await loops.process_writes(sync) == 0
    zoom.outage = False
    clock.travel(timedelta(minutes=5))
    assert await loops.process_writes(sync) == 1
    assert zoom.operations[-1] == zoom.operations[-2] and zoom.operations[-1][0] == "cancel_meeting"


async def test_cancel_when_insert_response_lost(client, anon, zoom, sync) -> None:
    await onboard(client)
    et = await event_type(client, locations=[LOCATION])
    booked = (await book(anon, et["id"], (await slots(anon, et["id"]))[0]["start"])).json()
    path = "/v1/public/bookings/" + booked["manage_url"].rsplit("/", 1)[1]
    zoom.outage = True
    assert await loops.process_writes(sync) == 0
    assert (await anon.post(path + "/cancel", json={"reason_code": "other"})).status_code == 200
    zoom.outage = False
    assert await loops.process_writes(sync) == 1
    assert zoom.operations[-1] == (
        "cancel_meeting",
        {"user_id": NEGAR, "request_id": zoom.operations[0][1]["request_id"]},
    )
    clock.travel(timedelta(minutes=5))
    assert await loops.process_writes(sync) == 0
    assert len(zoom.operations) == 2
