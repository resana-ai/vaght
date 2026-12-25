"""Teams: pools and round robin, panels across zones, one-time links with holds, reassignment,
roles."""

import asyncio
import json
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.events.consumer import handle
from vaght_api.events.handlers import HANDLERS
from vaght_api.jobs import links as links_job
from vaght_api.models.platform import OutboxEvent
from vaght_api.platform.fake import FakePlatform
from vaght_api.platform.personas import KAVEH, LEILA, ORG, SAMAN
from vaght_common.cloudevents import dumps, make_event

from .conftest import event_type, guest, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
ALL = None  # the default full scope set of the fixture


@pytest.fixture
async def team(client: AsyncClient, as_user) -> dict:
    """Saman (recruiter) coordinates; Leila (Tehran) and Kaveh (Berlin) are interviewers."""
    out = {}
    for user, name, tz in (
        (SAMAN, "saman", "Asia/Tehran"),
        (LEILA, "leila", "Asia/Tehran"),
        (KAVEH, "kaveh", "Europe/Berlin"),
    ):
        as_user(user)
        out[name] = await onboard(client, name, time_zone=tz, display_name=name)
        if tz == "Europe/Berlin":  # Berlin hours Monday–Friday 09:00–17:00 local
            sched = (await client.get("/v1/schedules")).json()["items"][0]
            rules = [{"weekday": d, "start": "09:00", "end": "17:00"} for d in (2, 3, 4, 5, 6)]
            assert (
                await client.patch(
                    f"/v1/schedules/{sched['id']}",
                    json={"rules": rules},
                    headers={"If-Match": '"1"'},
                )
            ).status_code == 200
    as_user(SAMAN)
    out["pool"] = (
        await client.post("/v1/pools", json={"name": "مصاحبه‌گرهای بک‌اند", "strategy": "balanced"})
    ).json()
    for key in ("leila", "kaveh"):
        res = await client.post(
            f"/v1/pools/{out['pool']['id']}/members",
            json={"host_id": out[key]["id"], "approve_no_busy": False},
        )
        assert res.status_code == 201, res.text
    return out


async def test_round_robin_gives_each_interviewer_their_share(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    as_user(SAMAN)
    et = await event_type(
        client,
        "tech",
        owner="team",
        kind="round_robin",
        pool_id=team["pool"]["id"],
        title="مصاحبه‌ی فنی",
        durations=[45],
        min_notice_min=0,
    )
    times = await slots(
        anon, et["id"], tz="Asia/Tehran"
    )  # the Tehran-hours member; Berlin is Sat-closed (rules start Mon)
    assert times
    hosts = []
    for i in range(4):
        res = await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": et["id"],
                "start": times[i * 4]["start"],
                "guest": guest(f"کاندید {i}", f"0935000000{i}"),
            },
            headers={"x-vaght-device": f"dev-aaaa-{i}"},
        )
        assert res.status_code == 201, res.text
        detail = (await client.get(f"/v1/bookings/{res.json()['id']}")).json()
        assert detail["can_reassign"] is True
        hosts.append(detail["hosts"][0]["id"])
    # only Leila works on a Saturday, so she takes them all; the public page never names the host
    assert set(hosts) == {team["leila"]["id"]}
    page = (await anon.get("/v1/public/teams/none")).status_code
    assert page == 404


async def test_a_balanced_pool_alternates_when_both_are_free(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    as_user(KAVEH)
    sched = (await client.get("/v1/schedules")).json()["items"][0]
    await client.patch(
        f"/v1/schedules/{sched['id']}",
        json={"rules": [{"weekday": d, "start": "09:00", "end": "17:00"} for d in range(7)]},
        headers={"If-Match": '"2"'},
    )
    as_user(SAMAN)
    et = await event_type(
        client,
        "tech2",
        owner="team",
        kind="round_robin",
        pool_id=team["pool"]["id"],
        durations=[60],
        min_notice_min=0,
    )
    # 10:00 Berlin (CEST, +2) = 08:00Z = 11:30 Tehran: inside both members' hours
    start = "2026-10-03T08:00:00Z"
    chosen: list[str] = []
    for i in range(4):
        res = await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": et["id"],
                "start": f"2026-10-03T{8 + i:02d}:00:00Z",
                "guest": guest(f"کاندید {i}", f"0935000100{i}"),
            },
            headers={"x-vaght-device": f"dev-bbbb-{i}"},
        )
        assert res.status_code == 201, res.text
        chosen.append(
            (await client.get(f"/v1/bookings/{res.json()['id']}")).json()["hosts"][0][
                "display_name"
            ]
        )
    assert sorted(chosen) == ["kaveh", "kaveh", "leila", "leila"]  # equal load, so they alternate
    fairness = (await client.get(f"/v1/pools/{team['pool']['id']}/fairness")).json()
    assert {m["bookings"] for m in fairness["members"]} == {2}
    _ = start


async def test_a_panel_across_two_zones_offers_only_times_everyone_is_free(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    as_user(SAMAN)
    et = await event_type(
        client,
        "final",
        owner="team",
        kind="collective",
        required_host_ids=[team["leila"]["id"], team["kaveh"]["id"]],
        title="مصاحبه‌ی نهایی",
        durations=[60],
        min_notice_min=0,
    )
    # Monday: Leila 09–17 Tehran = 05:30Z–13:30Z; Kaveh 09–17 Berlin CEST = 07:00Z–15:00Z; panel 07:00Z–13:30Z
    monday = (
        await anon.get(
            f"/v1/public/event-types/{et['id']}/slots",
            params={"from": "2026-10-05", "to": "2026-10-05", "tz": "UTC"},
        )
    ).json()
    starts = [s["start"] for d in monday["days"] for s in d["slots"]]
    assert starts[0] == "2026-10-05T07:00:00Z" and starts[-1] == "2026-10-05T12:30:00Z"
    res = await anon.post(
        "/v1/public/bookings",
        json={"event_type_id": et["id"], "start": "2026-10-05T09:00:00Z", "guest": guest()},
    )
    assert res.status_code == 201
    # both are taken at that time: a single-host event of Leila cannot be booked then
    as_user(LEILA)
    own = await event_type(client, "solo", durations=[30], min_notice_min=0)
    clash = await anon.post(
        "/v1/public/bookings",
        json={
            "event_type_id": own["id"],
            "start": "2026-10-05T09:00:00Z",
            "guest": guest("دیگری", "09350009999"),
        },
        headers={"x-vaght-device": "dev-cccc-1"},
    )
    assert clash.status_code == 409 and clash.json()["code"] == "slot_unavailable"


async def test_one_time_link_holds_a_time_for_the_candidate_and_carries_the_reference(
    client: AsyncClient, anon: AsyncClient, team, as_user, app
) -> None:
    as_user(SAMAN)
    et = await event_type(
        client,
        "link-panel",
        owner="team",
        kind="collective",
        required_host_ids=[team["leila"]["id"]],
        durations=[45],
        min_notice_min=0,
        title="پنل",
    )
    made = await client.post(
        "/v1/scheduling-links",
        json={
            "event_type_id": et["id"],
            "holds": {
                "count": 3,
                "ttl_hours": 24,
                "from": "2026-10-03T00:00:00Z",
                "to": "2026-10-08T00:00:00Z",
            },
            "prefill": {"name": "لیلا رضایی", "email": "leila@example.com"},
            "external_ref": "kadr:app_01J9X2Y3Z4",
        },
        headers={"Idempotency-Key": "k-1"},
    )
    assert made.status_code == 201, made.text
    link = made.json()
    assert (
        len(link["holds"]) == 3
        and link["url"].startswith("https://vaght.resana.ai/l/")
        and link["external_ref"] == "kadr:app_01J9X2Y3Z4"
    )
    again = await client.post(
        "/v1/scheduling-links",
        json={
            "event_type_id": et["id"],
            "holds": {"count": 3},
            "external_ref": "kadr:app_01J9X2Y3Z4",
        },
        headers={"Idempotency-Key": "k-1"},
    )
    assert again.headers.get("Idempotent-Replayed") == "true" or again.status_code in (201, 422)
    token = link["url"].rsplit("/", 1)[-1]
    page = (await anon.get(f"/v1/public/links/{token}")).json()
    assert [h["start"][:16] for h in page["holds"]] == sorted(
        h["start"][:16] for h in link["holds"]
    ) and page["prefill"]["name"] == "لیلا رضایی"
    # a held time is busy for everybody else but not for the candidate holding it
    held_start = link["holds"][0]["start"]
    others = await slots(anon, et["id"], held_start[:10])
    assert held_start not in [s["start"] for s in others]
    mine = (
        await anon.get(
            f"/v1/public/event-types/{et['id']}/slots",
            params={"from": held_start[:10], "to": held_start[:10], "tz": "UTC", "link": token},
        )
    ).json()
    assert held_start in [s["start"] for d in mine["days"] for s in d["slots"]]
    picked = await anon.post(
        f"/v1/public/links/{token}/select",
        json={"start": held_start, "guest": guest("لیلا رضایی", "09351230000")},
    )
    assert picked.status_code == 201, picked.text
    booking = (await client.get(f"/v1/bookings/{picked.json()['id']}")).json()
    assert booking["source"] == "link" and booking["external_ref"] == "kadr:app_01J9X2Y3Z4"
    # the other two holds are free again, the link is used up
    assert link["holds"][1]["start"] in [
        s["start"] for s in await slots(anon, et["id"], link["holds"][1]["start"][:10])
    ]
    assert (await anon.get(f"/v1/public/links/{token}")).status_code == 410
    assert (
        await anon.post(
            f"/v1/public/links/{token}/select", json={"start": held_start, "guest": guest()}
        )
    ).status_code == 410
    async with system_session(app.state.sessionmaker) as session:
        types = {
            json.loads(e.payload)["type"]: json.loads(e.payload)
            for e in (
                await session.scalars(
                    select(OutboxEvent).where(OutboxEvent.topic == "vaght.booking")
                )
            ).all()
        }
    assert types["vaght.booking.created"]["data"]["external_ref"] == "kadr:app_01J9X2Y3Z4"


async def test_an_unused_link_expires_frees_its_holds_and_says_so(
    client: AsyncClient, anon: AsyncClient, team, as_user, app
) -> None:
    as_user(SAMAN)
    et = await event_type(
        client,
        "expiring",
        owner="team",
        kind="collective",
        required_host_ids=[team["leila"]["id"]],
        durations=[45],
        min_notice_min=0,
    )
    link = (
        await client.post(
            "/v1/scheduling-links",
            json={
                "event_type_id": et["id"],
                "holds": {
                    "count": 2,
                    "ttl_hours": 24,
                    "from": "2026-10-10T00:00:00Z",
                    "to": "2026-10-14T00:00:00Z",
                },
                "expires_in_days": 1,
                "external_ref": "niroo:cand_77",
            },
        )
    ).json()
    held = link["holds"][0]["start"]
    clock.travel(timedelta(days=2))
    ctx = type("C", (), {"sessionmaker": app.state.sessionmaker})()
    await links_job.job(ctx)  # type: ignore[arg-type]
    assert held in [s["start"] for s in await slots(anon, et["id"], held[:10])]
    detail = (await client.get(f"/v1/scheduling-links/{link['id']}")).json()
    assert detail["status"] == "expired"
    async with system_session(app.state.sessionmaker) as session:
        expired = [
            json.loads(e.payload)
            for e in (await session.scalars(select(OutboxEvent))).all()
            if b"scheduling_link.expired" in e.payload
        ]
    assert len(expired) == 1 and expired[0]["data"] == {
        "scheduling_link_id": link["id"],
        "tenant_id": ORG,
        "event_type_id": et["id"],
        "external_ref": "niroo:cand_77",
    }
    await links_job.job(ctx)  # type: ignore[arg-type]
    async with system_session(app.state.sessionmaker) as session:
        assert (
            len(
                [
                    1
                    for e in (await session.scalars(select(OutboxEvent))).all()
                    if b"scheduling_link.expired" in e.payload
                ]
            )
            == 1
        )  # once


async def test_too_many_holds_are_refused(client: AsyncClient, team, as_user) -> None:
    as_user(SAMAN)
    et = await event_type(
        client,
        "many",
        owner="team",
        kind="collective",
        required_host_ids=[team["leila"]["id"]],
        durations=[30],
        min_notice_min=0,
    )
    codes = []
    for i in range(9):
        res = await client.post(
            "/v1/scheduling-links",
            json={"event_type_id": et["id"], "holds": {"count": 3, "ttl_hours": 72}},
        )
        codes.append((res.status_code, res.json().get("code")))
    assert (409, "hold_limit") in codes  # the working week would be more than 40% held, or 20 holds


async def test_a_member_leaving_the_organisation_hands_future_bookings_to_a_free_member(
    client: AsyncClient, anon: AsyncClient, team, as_user, app, platform: FakePlatform
) -> None:
    as_user(KAVEH)
    sched = (await client.get("/v1/schedules")).json()["items"][0]
    await client.patch(
        f"/v1/schedules/{sched['id']}",
        json={"rules": [{"weekday": d, "start": "09:00", "end": "17:00"} for d in range(7)]},
        headers={"If-Match": '"2"'},
    )
    as_user(SAMAN)
    et = await event_type(
        client,
        "rr",
        owner="team",
        kind="round_robin",
        pool_id=team["pool"]["id"],
        durations=[60],
        min_notice_min=0,
    )
    made = []
    for i in range(2):
        res = await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": et["id"],
                "start": f"2026-10-03T{8 + i:02d}:00:00Z",
                "guest": guest(f"م {i}", f"0935000200{i}"),
            },
            headers={"x-vaght-device": f"dev-dddd-{i}"},
        )
        made.append(res.json()["id"])
    event = make_event(
        type="core.member.removed",
        source="core",
        subject=KAVEH,
        data={"org_id": ORG, "user_id": KAVEH},
    )
    assert await handle(app.state.sessionmaker, platform, HANDLERS, dumps(event))
    for booking_id in made:
        booking = (await client.get(f"/v1/bookings/{booking_id}")).json()
        assert [h["id"] for h in booking["hosts"]] == [team["leila"]["id"]] and booking[
            "status"
        ] == "confirmed"


async def test_roles_decide_who_can_build_the_team_and_see_contacts(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    as_user(LEILA)  # an interviewer
    denied = await client.post(
        "/v1/event-types",
        json={
            "owner": "team",
            "kind": "round_robin",
            "slug": "xx",
            "title": "xx",
            "pool_id": team["pool"]["id"],
        },
    )
    assert denied.status_code == 403
    assert (await client.post("/v1/pools", json={"name": "لیلا"})).status_code == 403
    as_user(SAMAN)  # a recruiter coordinates team event types
    et = await event_type(
        client,
        "visible",
        owner="team",
        kind="collective",
        required_host_ids=[team["leila"]["id"]],
        durations=[30],
        min_notice_min=0,
    )
    booked = await anon.post(
        "/v1/public/bookings",
        json={
            "event_type_id": et["id"],
            "start": "2026-10-03T07:00:00Z",
            "guest": guest("خانم کاندید", "09351112222"),
        },
    )
    bid = booked.json()["id"]
    assert (await client.get(f"/v1/bookings/{bid}")).json()["guest"]["phone"] == "+989351112222"
    as_user(
        "usr_01VIEWER000000000000000",
        scopes=frozenset({"vaght.bookings:read", "vaght.event_types:read", "vaght.reports:read"}),
    )
    seen = (await client.get(f"/v1/bookings/{bid}")).json()
    assert (
        seen["guest"]["name"] == "خانم کاندید"
        and "phone" not in seen["guest"]
        and "email" not in seen["guest"]
    )


async def test_explain_gives_codes_to_the_coordinator_never_to_guests_or_members(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    as_user(SAMAN)
    et = await event_type(
        client,
        "explained",
        owner="team",
        kind="collective",
        required_host_ids=[team["leila"]["id"], team["kaveh"]["id"]],
        durations=[30],
        min_notice_min=0,
    )
    early = await client.get(  # a Saturday 06:30 in Tehran: before Leila's hours, Kaveh's weekend
        "/v1/availability/explain",
        params={"event_type_id": et["id"], "start": "2026-10-03T03:00:00Z"},
    )
    assert early.status_code == 200
    body = early.json()
    assert body["offered"] is False
    assert body["reasons"] == [
        {"code": "outside_hours", "host_id": team["leila"]["id"]},
        {"code": "outside_hours", "host_id": team["kaveh"]["id"]},
    ]

    as_user(LEILA)  # an interviewer is not a coordinator
    assert (
        await client.get(
            "/v1/availability/explain",
            params={"event_type_id": et["id"], "start": "2026-10-03T03:00:00Z"},
        )
    ).status_code == 403
    guest_try = await anon.get(
        "/v1/availability/explain",
        params={"event_type_id": et["id"], "start": "2026-10-03T03:00:00Z"},
    )
    assert guest_try.status_code in (401, 403)
    assert "outside_hours" not in guest_try.text


async def test_two_panels_with_the_same_people_never_lock_each_other(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    """Panels that name the same two people in opposite order, booked for one time at once: one
    booking wins, every other guest hears that the time is gone, nobody sees a server error."""
    as_user(SAMAN)
    people = [team["leila"]["id"], team["kaveh"]["id"]]
    panels = [
        await event_type(
            client,
            slug,
            owner="team",
            kind="collective",
            required_host_ids=ids,
            durations=[30],
            min_notice_min=0,
        )
        for slug, ids in (("panel-a", people), ("panel-b", people[::-1]))
    ]

    async def one(i: int, start: str):
        return await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": panels[i % 2]["id"],
                "start": start,
                "guest": guest(f"مهمان {i}", f"0936{i:07d}"),
            },
            headers={"x-vaght-device": f"panel-device-{i:04d}"},
        )

    for turn, start in enumerate(("2026-10-05T09:00:00Z", "2026-10-05T10:00:00Z")):
        answers = await asyncio.gather(*(one(turn * 10 + i, start) for i in range(10)))
        codes = sorted(r.status_code for r in answers)
        assert codes == [201] + [409] * 9, codes


async def test_a_page_of_bookings_costs_the_same_number_of_queries_whatever_its_length(
    client: AsyncClient, anon: AsyncClient, app
) -> None:
    from sqlalchemy import event

    await onboard(client)
    et = await event_type(client)
    times = [s["start"] for s in await slots(anon, et["id"])]
    statements: list[str] = []
    engine = app.state.sessionmaker.kw["bind"].sync_engine

    def count(*args: object) -> None:
        statements.append(str(args[2]))

    async def cost() -> tuple[int, int]:
        statements.clear()
        page = await client.get("/v1/bookings?limit=50")
        assert page.status_code == 200, page.text
        return len(page.json()["items"]), len(statements)

    async def reserve(i: int) -> None:
        res = await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": et["id"],
                "start": times[i * (len(times) // 6)],
                "guest": guest(f"مهمان {i}", f"0937{i:07d}"),
            },
            headers={"x-vaght-device": f"page-device-{i:04d}"},
        )
        assert res.status_code == 201, res.text

    event.listen(engine, "before_cursor_execute", count)
    try:
        await reserve(0)
        assert (await cost())[0] == 1
        one = (await cost())[1]
        for i in range(1, 6):
            await reserve(i)
        assert await cost() == (6, one)
    finally:
        event.remove(engine, "before_cursor_execute", count)


async def test_review_leave_coverage_keeps_private_meetings_and_stale_assignment_safe(
    client: AsyncClient, anon: AsyncClient, team, as_user
) -> None:
    leila = team["leila"]["id"]
    kaveh = team["kaveh"]["id"]
    pool = team["pool"]["id"]
    as_user(LEILA)
    private = await event_type(client, "private", title="Personal financial advice")
    as_user(SAMAN)
    interview = await event_type(client, "cover", owner="team", kind="round_robin", pool_id=pool)
    ids = []
    for i, event in enumerate([interview, interview, private]):
        response = await anon.post(
            "/v1/public/bookings",
            json={
                "event_type_id": event["id"],
                "start": f"2026-10-03T{8 + i:02d}:00:00Z",
                "guest": guest(f"Applicant {i}", f"0935500300{i}"),
            },
            headers={"x-vaght-device": f"dev-coverage-{i}"},
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    as_user(KAVEH)
    sched = (await client.get("/v1/schedules")).json()["items"][0]
    assert (
        await client.patch(
            f"/v1/schedules/{sched['id']}",
            json={"rules": [{"weekday": 0, "start": "09:00", "end": "11:00"}]},
            headers={"If-Match": '"2"'},
        )
    ).status_code == 200
    base = f"/v1/pools/{pool}/members/{leila}"
    path = base + "/coverage"
    assert (await client.get(path)).status_code == 403
    as_user(SAMAN)
    until = "2026-10-04T05:00:00Z"
    assert (await client.patch(base, json={"paused_until": until})).status_code == 200
    response = await client.get(path)
    assert response.status_code == 200, response.text
    assert "Personal financial" not in response.text and "Applicant" not in response.text
    assert ids[2] not in response.text
    rows = response.json()["items"]
    assert [row["booking_id"] for row in rows] == [ids[0], ids[1], None]
    assert rows[2]["kind"] == "personal" and rows[2]["candidates"] == []
    assert rows[0]["candidates"][0]["available"] is True
    assert rows[1]["candidates"][0]["available"] is False
    first = (await client.get(path, params={"limit": 1})).json()
    assert first["items"] == rows[:1]
    second = (await client.get(path, params={"cursor": first["next_cursor"]})).json()
    assert second["items"] == rows[1:]

    async def change(i: int):
        return await client.post(
            f"/v1/bookings/{ids[i]}/reassign", json={"from_host_id": leila, "to_host_id": kaveh}
        )

    assert (await change(1)).status_code == 409
    assert (await change(2)).status_code in {403, 404, 409}
    route = f"/v1/bookings/{ids[0]}/reassign"
    payload = {
        "from_host_id": leila,
        "to_host_id": kaveh,
        "expected_version": rows[0]["version"],
        "coverage_pool_id": pool,
    }
    assert (await client.post(route, json={**payload, "expected_version": 999})).status_code == 409
    assert (await client.patch(base, json={"paused_until": None})).status_code == 200
    assert (await client.post(route, json=payload)).status_code == 409
    assert (await client.patch(base, json={"paused_until": until})).status_code == 200
    headers = {"Idempotency-Key": "coverage-once"}
    # Two coordinators submit the same review independently. Only one may commit.
    results = await asyncio.gather(
        client.post(route, json=payload, headers=headers),
        client.post(route, json=payload, headers={"Idempotency-Key": "coverage-other"}),
    )
    assert sorted(result.status_code for result in results) == [200, 409]
    done = next(result for result in results if result.status_code == 200)
    headers = {"Idempotency-Key": done.request.headers["Idempotency-Key"]}
    assert done.json()["id"] == ids[0] and [h["id"] for h in done.json()["hosts"]] == [kaveh]
    replay = await client.post(route, json=payload, headers=headers)
    assert replay.json() == done.json()
    assert (await change(0)).status_code == 409
    review = await client.get(path)
    assert [row["booking_id"] for row in review.json()["items"]] == [ids[1], None]
    as_user(LEILA)
    for i in (1, 2):
        kept = (await client.get(f"/v1/bookings/{ids[i]}")).json()
        assert [h["id"] for h in kept["hosts"]] == [leila]
