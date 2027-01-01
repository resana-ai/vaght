"""Public scheduling links always resolve the correct published appointment."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
import segno
from httpx import AsyncClient

from vaght_api import clock
from vaght_api.platform.fake import FakePlatform
from vaght_api.platform.personas import ORG, SAMAN

from ..conftest import AsUser
from .conftest import SAT, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_widget_event_from_team_and_qr_link_never_open_personal_appointment(
    client: AsyncClient, anon: AsyncClient, as_user: AsUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = await onboard(client)
    personal = await event_type(client, "personal")
    team = await event_type(
        client,
        "engineering",
        owner="team",
        kind="collective",
        required_host_ids=[host["id"]],
        title="Engineering panel",
    )
    page = "/v1/org/team-page"
    display = {
        "team_page_enabled": True,
        "slug": "cedar",
        "display_name": "Cedar Works",
        "show_members": False,
    }
    assert (await client.patch(page, json=display)).status_code == 200
    settings = (await client.get(page)).json()
    assert settings["enabled"]
    assert settings["url"].endswith("/t/cedar")
    route = "/v1/public/teams/cedar"
    body = (await anon.get(route)).json()
    assert [item["id"] for item in body["event_types"]] == [team["id"]]
    assert not body.get("members")
    await client.patch(page, json={"show_members": True})
    assert len((await anon.get(route)).json()["members"]) == 1
    assert (await anon.get(route + "/event-types/personal")).status_code == 404
    assert (await anon.get(route + "/event-types/engineering")).json()["id"] == team["id"]
    assert (await client.post("/v1/embeds", json={"target": "event_type"})).status_code == 422
    created = await client.post(
        "/v1/embeds",
        json={
            "target": "event_type",
            "event_type_id": team["id"],
            "allowed_origins": ["https://careers.example/"],
        },
    )
    assert created.status_code == 201
    eid = created.json()["id"]
    route_embed = "/v1/public/embeds/" + eid
    widget = (await anon.get(route_embed)).json()
    assert widget["event_slug"] == "engineering"
    assert widget["team_slug"] == "cedar"
    assert widget["allowed_origins"] == ["https://careers.example"]
    assert "meet.example" not in str(widget)
    capture = Mock(wraps=segno.make)
    monkeypatch.setattr(segno, "make", capture)
    code = await client.get(f"/v1/embeds/{eid}/qr")
    assert code.headers["content-type"].startswith("image/svg+xml")
    assert capture.call_args is not None
    assert capture.call_args.args[0].endswith("/t/cedar/engineering")
    assert (await client.get(f"/v1/embeds/{eid}/qr?format=png")).content.startswith(b"\x89PNG")
    assert personal["id"] != team["id"]
    as_user(SAMAN)
    await onboard(client, "saman")
    assert (await client.get(f"/v1/embeds/{eid}/qr")).status_code == 404
    assert (await client.patch(f"/v1/embeds/{eid}", json={"hide_header": True})).status_code == 404
    as_user()
    await client.patch(page, json={"team_page_enabled": False})
    assert (await anon.get(route)).status_code == 404
    assert (await anon.get(route + "/event-types/engineering")).status_code == 404
    assert (await anon.get(route_embed)).status_code == 404
    assert (await client.get(f"/v1/embeds/{eid}/qr")).status_code == 404


async def test_hidden_direct_link_archival_and_embedded_details(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    path = "/v1/public/pages/negar"
    visible = await event_type(client, "team-intro")
    private = await event_type(client, "one-off", status="hidden")
    assert (await anon.get(path + "/event-types/not-listed")).status_code == 404
    assert [item["id"] for item in (await anon.get(path)).json()["event_types"]] == [visible["id"]]
    direct = path + "/event-types/one-off"
    chosen = (await anon.get(direct)).json()
    assert chosen["id"] == private["id"]
    assert "meet.example" not in str(chosen)
    assert (await anon.get("/v1/public/event-types/" + private["id"])).json()["id"] == private["id"]
    emb = await client.post(
        "/v1/embeds", json={"target": "event_type", "event_type_id": private["id"]}
    )
    eid = emb.json()["id"]
    assert (
        await client.patch(
            "/v1/embeds/" + eid,
            json={"allowed_origins": ["https://team.example/"], "hide_header": True},
        )
    ).status_code == 200
    assert [row["id"] for row in (await client.get("/v1/embeds")).json()["items"]] == [eid]
    widget = "/v1/public/embeds/" + eid
    public = (await anon.get(widget)).json()
    assert public["hide_header"]
    assert public["allowed_origins"] == ["https://team.example"]
    assert not public.get("team_slug")
    assert public["event_slug"] == "one-off"
    archive = await client.patch(
        "/v1/event-types/" + private["id"], headers={"If-Match": '"1"'}, json={"status": "archived"}
    )
    assert archive.status_code == 200
    for old in (direct, widget, "/v1/public/event-types/" + private["id"]):
        assert (await anon.get(old)).status_code == 404
    assert (await client.get(f"/v1/embeds/{eid}/qr")).status_code == 404
    assert (
        await client.post("/v1/host/username", json={"username": "negar-west"})
    ).status_code == 200
    assert (await anon.get(path, follow_redirects=False)).status_code == 301
    clock.travel(timedelta(days=91))
    assert (await anon.get(path)).status_code == 404


async def test_month_discovery_matches_daily_slots_and_reservations_release(
    client: AsyncClient, anon: AsyncClient
) -> None:
    await onboard(client)
    et = await event_type(client)
    found = await slots(anon, et["id"])
    days = "/v1/public/event-types/" + et["id"] + "/days"
    for month, cal in (("2026-10", "gregorian"), ("1405-07", "jalali")):
        result = await anon.get(days, params={"cal": cal, "month": month, "tz": "Asia/Tehran"})
        assert result.status_code == 200
        [day] = [row for row in result.json()["days"] if row["date"] == SAT]
        assert day["slots"] == len(found)
        assert day["date_jalali"].startswith("1405-07")
    past = (await anon.get(days, params={"month": "2026-09"})).json()
    assert past["next_available"]
    assert not any(day["slots"] for day in past["days"])
    path = "/v1/public/slot-reservations"
    chosen = found[0]["start"]
    hold = await anon.post(path, json={"event_type_id": et["id"], "start": chosen})
    assert hold.status_code == 201
    assert hold.json()["expires_in"] == 300
    release = path + "/" + hold.json()["id"]
    assert (await anon.delete(release)).status_code == 204
    assert (await anon.delete(release)).status_code == 204
    assert chosen in [item["start"] for item in await slots(anon, et["id"])]


async def test_schedule_replacement_overrides_and_ownership(
    client: AsyncClient, anon: AsyncClient, as_user: AsUser, platform: FakePlatform
) -> None:
    await onboard(client)
    path = "/v1/schedules"
    [old] = (await client.get(path)).json()["items"]
    assert (await client.delete(path + "/" + old["id"])).status_code == 409
    assert (
        await client.post(path, json={"name": "Interview", "time_zone": "Unknown/Zone"})
    ).status_code == 422
    assert (await client.post(path, json={"name": "Interview"})).status_code == 402
    plan = platform.entitlement_by_org[ORG]
    platform.entitlement_by_org[ORG] = plan.model_copy(
        update={"limits": {**plan.limits, "schedules": 2}}
    )
    created = await client.post(
        path,
        json={
            "name": "Interview",
            "is_default": True,
            "rules": [{"weekday": 0, "start": "10:00", "end": "12:00"}],
        },
    )
    assert created.status_code == 201
    current = created.json()
    assert created.headers["etag"] == '"1"'
    assert current["version"] == 1
    item = path + "/" + current["id"]
    et = await event_type(client, schedule_id=current["id"])
    override = item + "/overrides/" + SAT
    assert (
        await client.put(override, json={"kind": "closed", "note": "Reserve the morning"})
    ).status_code == 200
    assert await slots(anon, et["id"]) == []
    update = await client.put(
        override, json={"kind": "replace", "intervals": [{"start": "11:00", "end": "12:00"}]}
    )
    assert update.json()["note"] == "Reserve the morning"
    assert len(await slots(anon, et["id"])) == 1
    assert (await client.put(override, json={"kind": "closed", "note": None})).json()[
        "note"
    ] is None
    assert (await client.delete(override)).status_code == 204
    assert len(await slots(anon, et["id"])) > 1
    assert (
        await client.put(item + "/overrides/unknown", json={"kind": "closed"})
    ).status_code == 422
    assert (await client.delete(item + "/overrides/unknown")).status_code == 422
    patch = {"active_from": "2026-10-10", "active_to": "2026-10-01"}
    latest = next(s for s in (await client.get(path)).json()["items"] if s["id"] == current["id"])
    assert latest["version"] == current["version"]
    headers = {"If-Match": created.headers["etag"]}
    assert (await client.patch(item, json=patch, headers=headers)).status_code == 422
    assert (
        await client.patch(item, json={"time_zone": "Unknown/Zone"}, headers=headers)
    ).status_code == 422
    assert (
        await client.patch(
            item,
            json={"rules": [{"weekday": 0, "start": "09:00", "end": "12:00"}]},
            headers=headers,
        )
    ).status_code == 200
    assert (await client.patch(item, json=patch, headers=headers)).status_code == 412
    assert (await client.delete(path + "/" + old["id"])).status_code == 204
    as_user(SAMAN)
    await onboard(client, "saman")
    assert (await client.put(override, json={"kind": "closed"})).status_code == 404
    assert (await client.delete(item)).status_code == 404


async def test_event_type_creation_and_duplicate_return_usable_first_edit_versions(
    client: AsyncClient,
) -> None:
    await onboard(client)
    original = await event_type(client)
    assert original["version"] == 1
    endpoint = "/v1/event-types/" + original["id"]
    duplicate = await client.post(endpoint + "/duplicate")
    assert duplicate.status_code == 201
    copy = duplicate.json()
    assert copy["version"] == 1
    assert duplicate.headers["etag"] == '"1"'
    assert copy["status"] == "hidden"
    path = "/v1/event-types/" + copy["id"]
    headers = {"If-Match": duplicate.headers["etag"]}
    edited = await client.patch(path, json={"title": "Revised panel"}, headers=headers)
    assert edited.json()["version"] == 2
    assert (
        await client.patch(path, json={"title": "Outdated"}, headers=headers)
    ).status_code == 412
    assert (await client.get(endpoint)).json()["title"] == original["title"]
