"""Account lifecycle, guest page availability and coordinator access on real tenant rows."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.events.consumer import handle
from vaght_api.events.handlers import HANDLERS
from vaght_api.models.booking import EventType, Pool
from vaght_api.models.hosting import CalendarLink, Notice
from vaght_api.platform.personas import LEILA, ORG, SAMAN
from vaght_common.cloudevents import dumps, make_event

from .conftest import connect_test_calendar, event_type, onboard

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def dispatch(sync, platform, kind, fields, org=ORG):
    message = dumps(
        make_event(type=kind, source="core", subject="calendar", tenant_id=org, data=fields)
    )
    assert await handle(sync.sessionmaker, platform, HANDLERS, message)
    assert not await handle(sync.sessionmaker, platform, HANDLERS, message)


async def test_account_outage_needs_a_named_connection_in_the_right_org(client, platform, sync):
    await onboard(client)
    link = await connect_test_calendar(client)
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(CalendarLink, link["id"])
        row.connection_id = "con_company"
    failed = "core.connection.failed"
    await dispatch(sync, platform, failed, {})
    async with system_session(sync.sessionmaker) as session:
        links = (await session.scalars(select(CalendarLink))).all()
        assert len(links) == 2
        assert all(row.status == "active" for row in links)
    for kind in (failed, "core.connection.revoked"):
        await dispatch(sync, platform, kind, {"connection_id": "con_company"}, org="org_other")
        async with system_session(sync.sessionmaker) as session:
            assert (await session.get(CalendarLink, link["id"])).status == "active"
    await dispatch(sync, platform, failed, {"connection_id": "con_company"})
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(CalendarLink, link["id"])
        assert row.status == "error"
        assert row.last_error == "connection.failed"
        assert row.error_since == clock.now()
        [alert] = (await session.scalars(select(Notice))).all()
        assert alert.kind == "calendar_down"
        assert alert.host_id == row.host_id


async def test_published_pages_survive_other_product_uninstall_and_return_on_reactivation(
    client, anon, platform, sync
):
    await onboard(client)
    await event_type(client)
    page = "/v1/public/pages/negar"
    await dispatch(sync, platform, "core.product.uninstalled", {"product": "tik"})
    assert (await anon.get(page)).status_code == 200
    await dispatch(sync, platform, "core.product.uninstalled", {"product": "vaght"})
    assert (await anon.get(page)).status_code == 404
    await dispatch(sync, platform, "core.product.installed", {"product": "tik"})
    assert (await anon.get(page)).status_code == 404
    await dispatch(sync, platform, "core.product.installed", {"product": "vaght"})
    assert (await anon.get(page)).status_code == 200


async def test_entitlement_change_preserves_appointments_and_makes_pool_readonly(
    client, anon, platform, sync
):
    await onboard(client)
    first = await event_type(client, "discovery")
    clock.travel(timedelta(minutes=1))
    second = await event_type(client, "technical")
    calendar = await connect_test_calendar(client)
    pool = (await client.post("/v1/pools", json={"name": "Reviewers"})).json()
    plan = platform.entitlement_by_org[ORG]
    platform.entitlement_by_org[ORG] = plan.model_copy(
        update={"limits": {"calendars": 0, "event_types": 1}, "features": []}
    )
    await dispatch(sync, platform, "core.entitlement.changed", {"org_id": ORG})
    page = (await anon.get("/v1/public/pages/negar")).json()
    assert [item["id"] for item in page["event_types"]] == [first["id"]]
    async with system_session(sync.sessionmaker) as session:
        row = await session.get(EventType, second["id"])
        assert row.status == "hidden"
        assert row.version == second["version"] + 1
        assert not (await session.get(CalendarLink, calendar["id"])).check_conflicts
        assert (await session.get(Pool, pool["id"])).status == "readonly"


async def test_coordinator_can_change_caps_but_only_admin_can_accept_missing_calendar(
    client, as_user
):
    await onboard(client)
    as_user(LEILA)
    interviewer = await onboard(client, "leila")
    assert (await client.get("/v1/pools")).status_code == 403
    as_user(SAMAN)
    await onboard(client, "saman")
    created = await client.post("/v1/pools", json={"name": "Engineering panel"})
    path = "/v1/pools/" + created.json()["id"]
    version = {"If-Match": created.headers["etag"]}
    [pool] = (await client.get("/v1/pools")).json()["items"]
    assert pool["name"] == "Engineering panel"
    assert (await client.patch(path, json={"strategy": "priority"}, headers=version)).json()[
        "strategy"
    ] == "priority"
    assert (
        await client.patch(path, json={"name": "Replacement"}, headers=version)
    ).status_code == 412
    people = path + "/members"
    person = people + "/" + interviewer["id"]
    assert (await client.patch(person, json={"weight": 2})).status_code == 404
    assert (
        await client.post(people, json={"host_id": interviewer["id"], "approve_no_busy": True})
    ).status_code == 403
    assert (await client.post(people, json={"host_id": interviewer["id"]})).status_code == 201
    assert (
        await client.patch(person, json={"paused_until": "2026-10-03T12:00:00"})
    ).status_code == 422
    assert (await client.patch(person, json={"approve_no_busy": True})).status_code == 403
    accepted = await client.patch(
        person, json={"weight": 2, "daily_cap": 3, "paused_until": "2026-10-03T12:00:00Z"}
    )
    [member] = accepted.json()["members"]
    assert member["weight"] == 2
    assert member["daily_cap"] == 3
    assert member["no_busy"] and not member["no_busy_approved"]
    assert (await client.delete(path)).status_code == 403
    as_user()
    assert (await client.patch(person, json={"approve_no_busy": True})).status_code == 200
    fresh = await client.get(path)
    assert fresh.json()["members"][0]["no_busy_approved"]
    assert (await client.delete(path)).status_code == 204
    assert (await client.get(path)).status_code == 404
