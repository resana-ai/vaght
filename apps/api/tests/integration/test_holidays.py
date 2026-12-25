"""Official holidays, tentative lunar days and sudden closures (spec §3, acceptance checklist)."""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient

from vaght_api import clock
from vaght_api.platform.personas import NEGAR, SAMAN

from .conftest import SAT, book, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
OPS = frozenset({"vaght.ops:write"})
DATA = Path(__file__).resolve().parents[2] / "src" / "vaght_api" / "data"


async def publish_1405(
    client: AsyncClient, as_user, *, first: str = "usr_ops_a", second: str = "usr_ops_b"
) -> None:
    data = json.loads((DATA / "holidays_IR_1405.json").read_text())
    as_user(first, org=None, scopes=OPS)
    res = await client.post(
        "/v1/ops/holiday-sets",
        json={"region": "IR", "year": 1405, "days": data["days"], "source": data["source"]},
    )
    assert res.status_code == 201, res.text
    set_id = res.json()["id"]
    assert (
        await client.post(f"/v1/ops/holiday-sets/{set_id}/publish")
    ).status_code == 403  # the same person cannot publish
    as_user(second, org=None, scopes=OPS)
    published = await client.post(f"/v1/ops/holiday-sets/{set_id}/publish")
    assert published.status_code == 200 and published.json()["status"] == "published"
    as_user()


async def test_the_official_1405_holidays_are_closed_by_default_and_the_host_may_reopen(
    client: AsyncClient, anon: AsyncClient, as_user, app
) -> None:
    clock.freeze(
        __import__("datetime").datetime(2027, 1, 1, 6, 0, tzinfo=__import__("datetime").UTC)
    )
    await onboard(client)
    et = await event_type(client, min_notice_min=0)
    await publish_1405(client, as_user)
    # 22 Bahman 1405 (11 Feb 2027) is the Revolution day: a Thursday, closed for the whole day
    res = (
        await anon.get(
            f"/v1/public/event-types/{et['id']}/slots",
            params={"from": "2027-02-11", "to": "2027-02-11", "tz": "Asia/Tehran", "cal": "jalali"},
        )
    ).json()
    day = res["days"][0]
    assert (
        day["slots"] == []
        and day["holiday"]["kind"] == "official"
        and day["date_jalali"] == "1405-11-22"
    )
    # the normal Wednesday before is open
    assert await slots(anon, et["id"], "2027-02-10")
    # the host decides to work that day after all
    schedule = (await client.get("/v1/schedules")).json()["items"][0]
    put = await client.put(
        f"/v1/schedules/{schedule['id']}/overrides/2027-02-11",
        json={"kind": "replace", "intervals": [{"start": "10:00", "end": "12:00"}]},
    )
    assert put.status_code == 200
    assert [s["local"] for s in await slots(anon, et["id"], "2027-02-11")][:2] == ["10:00", "10:15"]


async def test_a_lunar_holiday_not_yet_announced_is_labelled_the_next_day_is_only_possible(
    client: AsyncClient, anon: AsyncClient, as_user
) -> None:
    clock.freeze(
        __import__("datetime").datetime(2026, 5, 1, 6, 0, tzinfo=__import__("datetime").UTC)
    )
    await onboard(client)
    et = await event_type(client, min_notice_min=0)
    await publish_1405(client, as_user)
    # Eid al-Adha is computed for 27 May 2026 (a Wednesday) and tentative: that day is closed
    # and the Thursday after is labelled "possible holiday" but still open
    closed = (
        await anon.get(
            f"/v1/public/event-types/{et['id']}/slots",
            params={"from": "2026-05-27", "to": "2026-05-28", "tz": "Asia/Tehran"},
        )
    ).json()["days"]
    by_date = {d["date"]: d for d in closed}
    assert (
        by_date["2026-05-27"]["slots"] == []
        and by_date["2026-05-27"]["holiday"]["tentative"] is True
    )
    thursday = by_date["2026-05-28"]
    assert thursday["holiday"]["kind"] == "possible" and thursday["slots"]  # open, with the label


async def test_a_sudden_closure_closes_days_in_a_minute_but_cancels_nothing(
    client: AsyncClient, anon: AsyncClient, as_user, app
) -> None:
    await onboard(client)
    et = await event_type(client)
    start = (await slots(anon, et["id"]))[4]["start"]
    booking = (await book(anon, et["id"], start)).json()
    as_user("usr_ops_a", org=None, scopes=OPS)
    draft = await client.post(
        "/v1/ops/sudden-closures",
        json={
            "regions": ["IR-THR"],
            "dates": [SAT],
            "scopes": ["all"],
            "cause": "pollution",
            "source_url": "https://ostan-th.example/notice/1",
            "announced_at": "2026-10-01T09:00:00Z",
        },
    )
    assert draft.status_code == 201, draft.text
    closure_id = draft.json()["id"]
    assert (await client.post(f"/v1/ops/sudden-closures/{closure_id}/publish")).status_code == 403
    as_user("usr_ops_b", org=None, scopes=OPS)
    published = (await client.post(f"/v1/ops/sudden-closures/{closure_id}/publish")).json()
    assert published["status"] == "published" and published["affected_bookings"] == 1
    as_user()
    day = (
        await anon.get(
            f"/v1/public/event-types/{et['id']}/slots",
            params={"from": SAT, "to": SAT, "tz": "Asia/Tehran"},
        )
    ).json()["days"][0]
    assert day["slots"] == [] and day["holiday"]["kind"] == "sudden"
    assert (await client.get(f"/v1/bookings/{booking['id']}")).json()[
        "status"
    ] == "confirmed"  # nothing cancelled
    impact = (await client.get(f"/v1/sudden-closures/{closure_id}/impact")).json()
    assert [b["booking_id"] for b in impact["bookings"]] == [booking["id"]]
    notices = (await client.get("/v1/host/notices")).json()["items"]
    assert any(n["kind"] == "closure" and n["data"]["count"] == 1 for n in notices)
    proposed = (
        await client.post(
            f"/v1/sudden-closures/{closure_id}/propose-reschedule", json={"all": True}
        )
    ).json()
    assert proposed["proposed"] == 1
    token = booking["manage_url"].rsplit("/", 1)[-1]
    page = (await anon.get(f"/v1/public/bookings/{token}")).json()
    assert len(page["proposal"]["alternatives"]) == 3 and all(
        a[:10] != SAT for a in page["proposal"]["alternatives"]
    )
    # the notice was wrong: the day opens again
    as_user("usr_ops_a", org=None, scopes=OPS)
    assert (await client.post(f"/v1/ops/sudden-closures/{closure_id}/retract")).json()[
        "status"
    ] == "retracted"
    as_user()
    assert await slots(anon, et["id"])
    assert (await client.get("/v1/host/notices")).json()["items"] == [] or all(
        n["kind"] != "closure" for n in (await client.get("/v1/host/notices")).json()["items"]
    )


async def test_a_closure_for_another_province_does_not_touch_a_tehran_host(
    client: AsyncClient, anon: AsyncClient, as_user
) -> None:
    await onboard(client)
    et = await event_type(client)
    as_user("usr_ops_a", org=None, scopes=OPS)
    row = (
        await client.post(
            "/v1/ops/sudden-closures",
            json={
                "regions": ["IR-ESF"],
                "dates": [SAT],
                "cause": "energy",
                "source_url": "https://ostan.example/n",
                "announced_at": "2026-10-01T09:00:00Z",
            },
        )
    ).json()
    as_user("usr_ops_b", org=None, scopes=OPS)
    await client.post(f"/v1/ops/sudden-closures/{row['id']}/publish")
    as_user()
    assert await slots(anon, et["id"])


async def test_the_public_calendar_lists_and_serves_an_ics_feed(
    client: AsyncClient, anon: AsyncClient, as_user
) -> None:
    await publish_1405(client, as_user)
    data = (await anon.get("/v1/holidays", params={"year": 1405, "region": "IR-THR"})).json()
    assert any(i["date_jalali"] == "1405-01-01" and i["title_fa"] == "نوروز" for i in data["items"])
    feed = await anon.get("/v1/holidays/1405/IR.ics")
    assert (
        feed.status_code == 200
        and "BEGIN:VCALENDAR" in feed.text
        and "DTSTART;VALUE=DATE:20260321" in feed.text
    )
    _ = (NEGAR, SAMAN)
