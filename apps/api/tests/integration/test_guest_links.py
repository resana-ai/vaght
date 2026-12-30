"""Scheduling links across host and guest contexts on PostgreSQL."""

from datetime import timedelta

import pytest

from vaght_api import clock
from vaght_api.platform.personas import LEILA

from .conftest import event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
LINKS = "/v1/scheduling-links"


async def test_pages_of_links_are_consistent_when_new_offers_arrive(client, anon, as_user):
    await onboard(client)
    event = await event_type(client)

    async def offer(ref):
        response = await client.post(
            LINKS, json={"event_type_id": event["id"], "external_ref": ref}
        )
        assert response.status_code == 201
        return response.json()

    originals = [await offer(f"job-{n}") for n in range(3)]
    first = (await client.get(LINKS, params={"limit": 2})).json()
    assert first["next_cursor"]
    assert len(first["items"]) == 2
    clock.travel(timedelta(minutes=1))
    fourth = await offer("job-4")
    second = (await client.get(LINKS, params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None
    assert {row["id"] for row in first["items"] + second["items"]} == {o["id"] for o in originals}
    latest = (await client.get(LINKS, params={"limit": 1})).json()
    assert latest["items"][0]["id"] == fourth["id"]
    [result] = (
        await client.get(LINKS, params={"external_ref": "job-1", "status": "active"})
    ).json()["items"]
    assert result["id"] == originals[1]["id"]
    assert (await client.get(LINKS, params={"cursor": "unknown"})).status_code == 400
    as_user(LEILA)
    await onboard(client, "leila")
    assert not (await client.get(LINKS)).json()["items"]
    assert (await client.get(LINKS + "/" + result["id"])).status_code == 404
    assert (await client.post(LINKS + "/" + result["id"] + "/revoke")).status_code == 404
    assert (await client.post(LINKS, json={"event_type_id": event["id"]})).status_code == 404


async def test_preferred_windows_return_concrete_times_and_stop_after_revocation(client, anon):
    await onboard(client)
    event = await event_type(client)
    created = await client.post(
        LINKS,
        json={
            "event_type_id": event["id"],
            "holds": {"count": 2, "from": "2026-10-03T00:00:00Z", "to": "2026-10-06T00:00:00Z"},
        },
    )
    assert created.status_code == 201
    offer = created.json()
    assert len(offer["holds"]) == 2
    detail = LINKS + "/" + offer["id"]
    guest = "/v1/public/links/" + offer["url"].rsplit("/", 1)[-1]
    assert (await anon.get(guest)).status_code == 200
    preferences = guest + "/preferences"
    window = {"start": "2026-10-03T10:00:00+03:30", "end": "2026-10-03T12:00:00+03:30"}
    wrong = {"start": window["end"], "end": window["start"]}
    assert (await anon.post(preferences, json={"windows": [wrong]})).status_code == 422
    submitted = await anon.post(preferences, json={"windows": [window]})
    assert submitted.status_code == 201
    assert submitted.json()["windows"] == [
        {"start": "2026-10-03T06:30:00Z", "end": "2026-10-03T08:30:00Z"}
    ]
    shown = (await client.get(detail)).json()
    [answer] = shown["preferences"]
    assert answer["id"] == submitted.json()["id"]
    assert 1 <= len(shown["suggestions"]) <= 3
    assert (await client.post(detail + "/revoke")).json()["status"] == "revoked"
    assert (await client.post(detail + "/revoke")).status_code == 409
    assert (await anon.get(guest)).status_code == 410
    assert (await anon.post(preferences, json={"windows": [window]})).status_code == 410
    final = (await client.get(detail)).json()
    assert all(h["status"] == "released" for h in final["holds"])
    assert final["preferences"] == shown["preferences"]
    assert final["suggestions"] == []


async def test_manual_hold_extension_has_a_fixed_limit_and_release_restores_the_time(
    client, anon, as_user
):
    await onboard(client)
    event = await event_type(client)
    start = (await slots(anon, event["id"]))[0]["start"]
    payload = {"event_type_id": event["id"], "start": start, "ttl_hours": 10}
    result = await client.post("/v1/holds", json=payload)
    assert result.status_code == 201
    hold = result.json()
    assert start not in [s["start"] for s in await slots(anon, event["id"])]
    path = "/v1/holds/" + hold["id"]
    as_user(LEILA)
    await onboard(client, "leila")
    assert (await client.delete(path)).status_code == 404
    as_user()
    extended = await client.patch(path, json={"extend_hours": 72})
    assert extended.json()["expires_at"] == hold["max_expires_at"]
    assert (await client.delete(path)).status_code == 204
    assert (await client.patch(path, json={"extend_hours": 1})).status_code == 409
    assert start in [s["start"] for s in await slots(anon, event["id"])]
