"""A failed inline reservation and the worker retry must agree on the booking."""

from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import AnyHttpUrl

from vaght_api.services import sohbat
from vaght_sync.loops import Context, retry_rooms

from .conftest import NEGAR, ORG, book, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_a_standalone_host_cannot_offer_an_unconnected_room(client: AsyncClient) -> None:
    await onboard(client)
    assert not (await client.get("/v1/me")).json()["providers"]["sohbat"]
    result = await client.post(
        "/v1/event-types",
        json={
            "title": "Support",
            "slug": "interview",
            "durations": [30],
            "locations": [{"kind": "sohbat"}],
        },
    )
    assert result.status_code == 409
    assert result.json()["code"] == "sohbat_unavailable"


async def test_worker_recovers_only_the_current_booking(
    client: AsyncClient,
    anon: AsyncClient,
    sync: Context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sync.settings, "sohbat_enabled", True)
    monkeypatch.setattr(sync.settings, "sohbat_url", AnyHttpUrl("https://sohbat.test"))
    attempts: list[dict[str, Any]] = []

    async def reserve(*args: Any, **kwargs: Any) -> dict[str, str] | None:
        attempts.append(kwargs)
        if len(attempts) < 3:
            return None
        return {"id": "lvs_1", "room_url": "https://sohbat.test/live/lvs_1"}

    monkeypatch.setattr(sohbat, "create_room", reserve)
    await onboard(client)
    event = await event_type(client, locations=[{"kind": "sohbat", "url": "https://other.test"}])
    times = await slots(anon, event["id"])
    booked = (await book(anon, event["id"], times[0]["start"])).json()
    assert "url" not in booked["location"]
    path = "/v1/public/bookings/" + booked["manage_url"].rsplit("/", 1)[-1]
    moved = (await anon.post(path + "/reschedule", json={"start": times[8]["start"]})).json()
    assert await retry_rooms(sync) == 1
    assert await retry_rooms(sync) == 0
    assert len(attempts) == 3
    assert attempts[1] == attempts[2]
    assert attempts[1] == {
        "booking_id": moved["id"],
        "previous_booking_id": booked["id"],
        "tenant_id": ORG,
        "event_type_id": event["id"],
        "interviewer_id": NEGAR,
        "title": event["title"],
        "start_iso": moved["start"],
    }
    assert (await anon.get(path)).json()["location"]["url"] == "https://sohbat.test/live/lvs_1"
