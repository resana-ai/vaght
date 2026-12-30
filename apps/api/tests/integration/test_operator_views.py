"""Operational views must reflect the published calendar and the exact reported page."""

import pytest

from .conftest import onboard
from .test_holidays import OPS, publish_1405

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_holiday_revision_preview_preserves_published_calendar(client, as_user):
    path = "/v1/ops/holiday-sets"
    await publish_1405(client, as_user)
    assert (await client.get(path)).status_code == 403
    as_user("usr_ops_a", org=None, scopes=OPS)
    assert not (await client.get(path + "?year=1406")).json()["items"]
    [published] = (await client.get(path + "?year=1405")).json()["items"]
    assert published["status"] == "published"
    [first, *days] = published["days"]
    revision = await client.post(
        path, json={"year": 1405, "days": days, "source": "Planning update"}
    )
    assert revision.status_code == 201
    item = revision.json()
    preview = path + "/" + item["id"] + "/diff"
    result = (await client.get(preview)).json()
    assert result["against"] == published["id"]
    assert result["diff"] == item["diff"]
    assert result["diff"]["removed"] == [first["date"]]
    assert (await client.get(path + "/missing/diff")).status_code == 404
    assert (await client.post(path + "/missing/publish")).status_code == 404
    current = (await client.get(path)).json()["items"]
    assert [x["id"] for x in current] == [item["id"], published["id"]]
    assert (await client.get("/v1/ops/sudden-closures")).json() == {"items": []}
    assert (await client.post("/v1/ops/sudden-closures/missing/publish")).status_code == 404
    assert (await client.post("/v1/ops/sudden-closures/missing/retract")).status_code == 404


@pytest.mark.parametrize("decision", ["dismiss", "hide", "suspend"])
async def test_report_operator_queue_and_public_status(client, anon, as_user, decision):
    host = await onboard(client)
    page = "/v1/public/pages/negar"
    assert (await anon.get(page)).status_code == 200
    target = host["id"] if decision == "suspend" else "negar"
    response = await anon.post(
        "/v1/public/abuse-reports",
        json={"target_kind": "page", "target": target, "reason": "Duplicated page"},
    )
    assert response.status_code == 201
    assert response.json()["status"] == "open"
    rid = response.json()["id"]
    path = "/v1/ops/abuse-reports"
    assert (await client.get(path)).status_code == 403
    endpoint = path + "/" + rid + "/decisions"
    payload = {"decision": decision}
    as_user("usr_ops_a", org=None, scopes=OPS, agent="agent")
    assert (await client.post(endpoint, json=payload)).status_code == 403
    as_user("usr_ops_a", org=None, scopes=OPS)
    [queued] = (await client.get(path)).json()["items"]
    assert queued["id"] == rid
    assert queued["target_id"] == target
    assert "reporter_hash" not in queued
    assert (await client.post(path + "/missing/decisions", json=payload)).status_code == 404
    outcome = (await client.post(endpoint, json=payload)).json()
    state = "dismissed" if decision == "dismiss" else "actioned"
    assert outcome == {"id": rid, "decision": decision, "status": state}
    assert (await client.get(path)).json() == {"items": []}
    [archived] = (await client.get(path + "?status=" + state)).json()["items"]
    assert archived["id"] == rid
    assert (await anon.get(page)).status_code == (200 if decision == "dismiss" else 404)


async def test_operator_records_address_release_once(client, as_user):
    as_user("usr_ops_a", org=None, scopes=OPS)
    path = "/v1/ops/usernames/cedarworks/release"
    for _ in range(2):
        result = await client.post(path, json={"note": "Confirmed company address"})
        assert result.json() == {"username": "cedarworks", "released": True}
