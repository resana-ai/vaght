"""Calendar, alert and digest jobs over the real scheduling tables."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from vaght_api import clock
from vaght_api.errors import Problem
from vaght_api.jobs import (
    closure_alerts,
    digest,
    each_tenant,
    fairness,
    holds,
    holiday_due,
    nowruz,
    quota,
    reminders,
    usernames,
)
from vaght_api.models.hosting import Host
from vaght_api.platform.personas import NEGAR, ORG, SAMAN
from vaght_common.jalali import to_gregorian

from ..unit.test_platform_http import body
from ..unit.test_platform_http import platform as http_platform
from .conftest import SAT, book, event_type, guest, onboard, slots
from .test_holidays import OPS
from .test_reminders_privacy import ctx

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def set_digest(client, when: str):
    path = "/v1/host/settings"
    old = await client.get(path)
    updated = await client.patch(
        path, json={"daily_digest_at": when}, headers={"If-Match": old.headers["etag"]}
    )
    assert updated.status_code == 200
    stale = await client.patch(
        path, json={"daily_digest_at": "00:01"}, headers={"If-Match": old.headers["etag"]}
    )
    assert stale.status_code == 412


async def test_two_runners_retry_the_same_daily_delivery_without_colliding_across_hosts(
    client, app, as_user
):
    await onboard(client)
    await set_digest(client, "09:30")
    as_user(SAMAN)
    await onboard(client, "saman", time_zone="Europe/Berlin")
    await set_digest(client, "08:00")
    service, requests = http_platform(lambda request: httpx.Response(202, json={"accepted": 1}))
    scope = ctx(app, service)
    try:
        assert await asyncio.gather(digest.job(scope), digest.job(scope)) == [2, 2]
        assert await digest.job(scope) == 2
        deliveries = [r for r in requests if r.url.path == "/platform/v1/notifications"]
        assert len(deliveries) == 6
        keys = {}
        for row in deliveries:
            recipient = body(row)["user_ids"][0]
            keys.setdefault(recipient, set()).add(row.headers["idempotency-key"])
            assert row.headers["x-resana-org"] == ORG
        assert set(keys) == {NEGAR, SAMAN}
        assert all(len(items) == 1 for items in keys.values())
        assert keys[NEGAR].isdisjoint(keys[SAMAN])
        clock.travel(timedelta(minutes=1))
        assert await digest.job(scope) == 0
        clock.travel(timedelta(hours=23, minutes=59))
        assert await digest.job(scope) == 2
        assert all(
            row.headers["idempotency-key"] not in keys[body(row)["user_ids"][0]]
            for row in requests[-2:]
        )
    finally:
        await service.aclose()


async def test_repeating_local_hour_delivers_once_per_host_and_skips_no_other_recipient(
    client, app, as_user, platform
):
    await onboard(client, time_zone="Europe/Berlin")
    await set_digest(client, "02:30")
    as_user(SAMAN)
    await onboard(client, "saman", time_zone="Europe/Berlin")
    await set_digest(client, "02:30")
    context = ctx(app, platform)
    clock.freeze(datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
    await asyncio.gather(digest.job(context), digest.job(context))
    clock.travel(timedelta(hours=1))
    await digest.job(context)
    assert sorted(row["user_id"] for row in platform.notifications) == sorted([NEGAR, SAMAN])
    service, requests = http_platform(lambda request: httpx.Response(409))
    try:
        with pytest.raises(Problem):
            await digest.job(ctx(app, service))
        assert len([r for r in requests if r.url.path == "/platform/v1/notifications"]) == 2
    finally:
        await service.aclose()


async def test_nowruz_and_bahman_are_local_days_and_notices_stay_scoped(
    client, as_user, app, platform
):
    await onboard(client)
    context = ctx(app, platform)
    assert await holiday_due.job(context) == 0
    assert await nowruz.job(context) == 0
    clock.freeze(datetime.combine(to_gregorian(1405, 11, 1), datetime.min.time(), tzinfo=UTC))
    assert await holiday_due.job(context) == 1
    clock.freeze(datetime.combine(to_gregorian(1405, 12, 1), datetime.min.time(), tzinfo=UTC))
    assert await nowruz.job(context) == 1
    await nowruz.job(context)
    [entry] = (await client.get("/v1/host/notices")).json()["items"]
    assert entry["kind"] == "nowruz"
    assert entry["data"] == {
        "from": to_gregorian(1406, 1, 1).isoformat(),
        "to": to_gregorian(1406, 1, 13).isoformat(),
        "jalali_year": 1406,
    }
    resolve = f"/v1/host/notices/{entry['id']}/resolve"
    as_user(SAMAN)
    await onboard(client, "saman")
    assert (await client.post(resolve)).status_code == 404
    as_user()
    assert (await client.post(resolve)).status_code == 204
    assert (await client.get("/v1/host/notices")).json()["items"] == []
    [resolved] = (await client.get("/v1/host/notices", params={"open_only": False})).json()["items"]
    assert resolved["resolved_at"] is not None


async def test_booking_quota_and_closure_notice_use_exactly_one_recipient(
    client, anon, as_user, platform, app
):
    await onboard(client, phone="09351112233")
    et = await event_type(client)
    starts = await slots(anon, et["id"])
    booked = await book(
        anon, et["id"], starts[8]["start"], guest=guest(phone="09353332211", channels=["sms"])
    )
    assert booked.status_code == 201
    context = ctx(app, platform)
    assert await quota.job(context) == 0
    await reminders.job(context)
    plan = platform.entitlement_by_org[ORG]
    platform.entitlement_by_org[ORG] = plan.model_copy(
        update={"limits": {**plan.limits, "sms_monthly": 1}}
    )
    assert await quota.job(context) == 1
    await quota.job(context)
    notices = (await client.get("/v1/host/notices")).json()["items"]
    [warning] = [n for n in notices if n["kind"] == "sms_quota"]
    assert warning["data"]["percent"] == 100
    as_user("usr_ops_a", org=None, scopes=OPS)
    draft = await client.post(
        "/v1/ops/sudden-closures",
        json={
            "regions": ["IR-THR"],
            "dates": [SAT],
            "scopes": ["all"],
            "cause": "pollution",
            "source_url": "https://notice.example/1",
            "announced_at": "2026-10-01T09:00:00Z",
        },
    )
    assert draft.status_code == 201
    as_user("usr_ops_b", org=None, scopes=OPS)
    assert (
        await client.post(f"/v1/ops/sudden-closures/{draft.json()['id']}/publish")
    ).status_code == 200
    assert await closure_alerts.job(context) == 0
    clock.freeze(datetime(2026, 10, 3, 3, 30, tzinfo=UTC))
    assert await closure_alerts.job(context) == 1
    assert await closure_alerts.job(context) == 0
    [notice] = [
        m for m in platform.messages if (m.get("idempotency_key") or "").startswith("closure07:")
    ]
    assert notice["to"] == "+989351112233"
    as_user()
    assert (await client.get("/v1/bookings/" + booked.json()["id"])).json()["status"] == "confirmed"


async def test_link_hold_time_warning_then_expiry_and_release_of_username(
    client, anon, app, platform
):
    await onboard(client)
    et = await event_type(client)
    context = ctx(app, platform)
    link = await client.post(
        "/v1/scheduling-links",
        json={
            "event_type_id": et["id"],
            "holds": {
                "count": 2,
                "ttl_hours": 24,
                "from": "2026-10-10T00:00:00Z",
                "to": "2026-10-14T00:00:00Z",
            },
            "expires_in_days": 2,
        },
    )
    assert link.status_code == 201
    assert await holds.job(context) == 0
    clock.travel(timedelta(hours=23))
    assert await holds.job(context) == 2
    assert await holds.job(context) == 0
    warnings = [
        n
        for n in (await client.get("/v1/host/notices")).json()["items"]
        if n["kind"] == "hold_expiring"
    ]
    assert len(warnings) == 2
    clock.travel(timedelta(hours=2))
    assert await holds.job(context) == 2
    assert await holds.job(context) == 0
    path = "/v1/host/username"
    for name in ("negar", "negar-design", "negar-hiring", "negar-operations"):
        result = await client.post(path, json={"username": name})
        assert result.status_code == 200
    assert (await client.post(path, json={"username": "negar-more"})).status_code == 409
    assert await usernames.job(context) == 0
    clock.travel(timedelta(days=181))
    assert await usernames.job(context) == 3
    assert await usernames.job(context) == 0
    assert (await anon.get("/v1/public/pages/negar")).status_code == 404


async def test_fairness_and_tenant_select_one_context_per_team(client, app, platform):
    await onboard(client)
    assert (
        await client.post("/v1/pools", json={"name": "Design", "strategy": "balanced"})
    ).status_code == 201
    context = ctx(app, platform)
    assert await fairness.job(context) == 0
    users = []

    async def visit(db, tenant):
        users.extend((await db.scalars(select(Host.user_id))).all())
        return 1

    assert await each_tenant(context, Host.tenant_id, visit) == 1
    assert users == [NEGAR]
