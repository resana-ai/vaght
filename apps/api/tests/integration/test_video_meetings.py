"""Private video meeting capabilities are assigned only on confirmed bookings."""

import asyncio
import re

import pytest

from vaght_api.db import system_session
from vaght_api.models.booking import EventType
from vaght_api.platform.personas import VIEWER

from .conftest import LEILA, NEGAR, book, event_type, guest, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
BASE = "https://video.example.test/company"
ZOOM = "https://us02web.zoom.us/j/12345678901?pwd=Private-token"
TEAMS = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_MzQz%40thread.v2/0?context=%7B%7D"


async def test_video_gates_and_organization_policy(client, sync, monkeypatch) -> None:
    await onboard(client)
    settings = (await client.get("/v1/me")).json()
    assert not settings["providers"]["jitsi"]
    assert settings["providers"]["jitsi_base_url"] is None
    assert {"zoom", "teams", "jitsi"}.issubset(settings["allowed_locations"])
    body = {"title": "Room", "slug": "room", "durations": [60], "locations": [{"kind": "jitsi"}]}
    assert (await client.post("/v1/event-types", json=body)).status_code == 409
    monkeypatch.setattr(sync.settings, "jitsi_base_url", BASE)
    providers = (await client.get("/v1/me")).json()["providers"]
    assert providers["jitsi"] and providers["jitsi_base_url"] == BASE
    injected = {**body, "locations": [{"kind": "jitsi", "url": "https://attacker.example/guess"}]}
    assert (await client.post("/v1/event-types", json=injected)).status_code == 422
    config = await client.get("/v1/org/settings")
    restricted = await client.patch(
        "/v1/org/settings",
        json={"allowed_locations": ["phone"]},
        headers={"If-Match": config.headers["etag"]},
    )
    assert restricted.status_code == 200
    assert (await client.get("/v1/me")).json()["allowed_locations"] == ["phone"]
    assert (await client.post("/v1/event-types", json=body)).status_code == 409


async def test_private_jitsi_rotates_on_move_and_disappears_after_cancel(
    client, anon, sync, monkeypatch, as_user
) -> None:
    monkeypatch.setattr(sync.settings, "jitsi_base_url", BASE)
    await onboard(client)
    et = await event_type(client, locations=[{"kind": "jitsi"}, {"kind": "phone"}])
    assert BASE not in (await anon.get("/v1/public/pages/negar")).text
    times = await slots(anon, et["id"])
    data = {
        "event_type_id": et["id"],
        "start": times[0]["start"],
        "guest": guest(),
        "location_choice": "jitsi",
    }
    headers = {"Idempotency-Key": "video-test"}
    response = await anon.post("/v1/public/bookings", json=data, headers=headers)
    assert response.status_code == 201, response.text
    booked = response.json()
    link = booked["location"]["url"]
    assert re.fullmatch(re.escape(BASE) + "/vaght-[0-9a-f]{48}", link)
    path = "/v1/public/bookings/" + booked["manage_url"].rsplit("/", 1)[1]
    assert (await anon.get(path)).json()["location"]["url"] == link
    host_path = "/v1/bookings/" + booked["id"]
    assert (await client.get(host_path)).json()["location"]["url"] == link
    as_user(VIEWER)
    assert link not in (await client.get(host_path)).text
    as_user(NEGAR)
    feed = (await client.post("/v1/calendar-feeds")).json()
    text = (await anon.get("/" + feed["url"].split("/api/", 1)[1])).text
    assert "BEGIN:VEVENT" in text and "video.example.test" not in text
    moved = (await anon.post(path + "/reschedule", json={"start": times[8]["start"]})).json()
    second = moved["location"]["url"]
    assert second.startswith(BASE + "/vaght-") and second != link
    assert link not in (await client.get(host_path)).text
    assert (await anon.get(path)).json()["location"]["url"] == second
    assert (await anon.post(path + "/cancel", json={"reason_code": "other"})).status_code == 200
    assert second not in (await anon.get(path)).text
    assert BASE not in (await anon.get(path + "/ics")).text
    assert second not in (await client.get("/v1/bookings/" + moved["id"])).text
    replay = await anon.post("/v1/public/bookings", json=data, headers=headers)
    assert replay.headers["Idempotent-Replayed"] == "true" and link not in replay.text


@pytest.mark.parametrize(("kind", "url"), [("zoom", ZOOM), ("teams", TEAMS)])
async def test_supplied_meeting_links_are_not_public(client, anon, as_user, kind, url) -> None:
    await onboard(client)
    et = await event_type(client, locations=[{"kind": kind, "url": url}])
    assert et["locations"][0]["url"] == url
    as_user(LEILA)
    detail = await client.get("/v1/event-types/" + et["id"])
    assert detail.status_code == 200 and url not in detail.text
    as_user(NEGAR)
    assert url not in (await anon.get("/v1/public/pages/negar")).text
    booking = (await book(anon, et["id"], (await slots(anon, et["id"]))[0]["start"])).json()
    assert booking["location"]["url"] == url
    path = "/v1/public/bookings/" + booking["manage_url"].rsplit("/", 1)[1]
    await anon.post(path + "/cancel", json={"reason_code": "other"})
    assert url not in (await anon.get(path)).text


async def test_approval_defers_jitsi_until_confirmed_and_booking_rechecks_configuration(
    client, anon, monkeypatch, sync
) -> None:
    monkeypatch.setattr(sync.settings, "jitsi_base_url", BASE)
    await onboard(client)
    et = await event_type(client, locations=[{"kind": "jitsi"}])
    times = await slots(anon, et["id"])
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(EventType, et["id"])
        row.requires_approval = True
    booking = (await book(anon, et["id"], times[0]["start"])).json()
    assert booking["status"] == "pending_approval" and not booking["location"].get("url")
    path = "/v1/public/bookings/" + booking["manage_url"].rsplit("/", 1)[1]
    assert BASE not in (await anon.get(path + "/ics")).text
    host_path = "/v1/bookings/" + booking["id"]
    monkeypatch.setattr(sync.settings, "jitsi_base_url", "")
    assert (await client.post(host_path + "/approve")).status_code == 409
    assert (await book(anon, et["id"], times[8]["start"])).status_code == 409
    monkeypatch.setattr(sync.settings, "jitsi_base_url", BASE)
    assert (await client.post(host_path + "/approve")).status_code == 200
    assert (await anon.get(path)).json()["location"]["url"].startswith(BASE + "/vaght-")


async def test_simultaneous_selection_and_rescheduling_consume_one_invitation(
    client, anon, sync, monkeypatch
) -> None:
    monkeypatch.setattr(sync.settings, "jitsi_base_url", BASE)
    await onboard(client)
    et = await event_type(client, locations=[{"kind": "jitsi"}], durations=[30])
    link = (await client.post("/v1/scheduling-links", json={"event_type_id": et["id"]})).json()
    public = "/v1/public/links/" + link["url"].rsplit("/", 1)[1]
    times = await slots(anon, et["id"])
    replies = await asyncio.gather(
        *[
            anon.post(public + "/select", json={"guest": guest(), "start": times[index]["start"]})
            for index in (0, 4, 8)
        ]
    )
    assert sorted(response.status_code for response in replies) == [201, 410, 410]
    booking = next(response.json() for response in replies if response.status_code == 201)
    private = "/v1/public/bookings/" + booking["manage_url"].rsplit("/", 1)[1]
    moved = await anon.post(private + "/reschedule", json={"start": times[-1]["start"]})
    assert moved.status_code == 200, moved.text
    assert moved.json()["location"]["url"] != booking["location"]["url"]
    detail = (await client.get("/v1/scheduling-links/" + link["id"])).json()
    assert detail["uses"] == 1 and detail["status"] == "used"
    await anon.post(private + "/cancel", json={"reason_code": "other"})
    assert (await anon.get(public)).status_code == 410
