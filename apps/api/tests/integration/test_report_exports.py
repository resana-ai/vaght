"""The report and the manager's CSV share scope, start time boundaries and chart buckets."""

import csv
import io
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.models.booking import Booking
from vaght_api.platform.fake import FakePlatform
from vaght_api.platform.personas import LEILA, ORG

from .conftest import event_type, onboard

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize("cal", ["jalali", "gregorian"])
@pytest.mark.parametrize("group", ["day", "week", "month"])
async def test_export_matches_chart(
    app: Any, as_user: Any, client: AsyncClient, platform: FakePlatform, cal: str, group: str
) -> None:
    as_user(LEILA)
    host = await onboard(client, "leila")
    event = await event_type(client)
    end = clock.now()
    start = end - timedelta(days=90)
    async with system_session(app.state.sessionmaker) as session:
        for index, (when, status) in enumerate(
            [
                (start - timedelta(seconds=1), "confirmed"),
                (start, "cancelled"),
                (start + timedelta(seconds=1), "completed"),
                (end - timedelta(seconds=1), "no_show"),
                (end, "confirmed"),
                (end + timedelta(days=1), "confirmed"),
                (start, "confirmed"),  # a different host
            ]
        ):
            session.add(
                Booking(
                    id=f"bkg_case_{index}",
                    tenant_id=ORG,
                    event_type_id=event["id"],
                    host_ids=[host["id"] if index != 6 else "other"],
                    start_at=when,
                    end_at=when + timedelta(minutes=30),
                    duration_min=30,
                    status=status,
                    created_at=start - timedelta(days=3),
                )
            )
    fields = {"from": start.isoformat(), "to": end.isoformat(), "group_by": group, "cal": cal}
    overview = await client.get("/v1/reports/overview", params=fields)
    assert overview.status_code == 200, overview.text
    chart = overview.json()
    assert chart["total"] == 3
    assert chart["by_status"] == {"cancelled": 1, "completed": 1, "no_show": 1}
    future = await client.get(
        "/v1/reports/overview",
        params={
            **fields,
            "from": fields["to"],
            "to": (end + timedelta(days=30)).isoformat(),
        },
    )
    assert future.json()["by_status"] == {"confirmed": 2}
    result = await client.post("/v1/exports", json={"format": "csv", **fields})
    assert result.status_code == 202, result.text
    assert result.json()["status"] == "done" and result.json()["url"]
    (raw,) = platform.files.values()
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert [(r["period"], int(r["total"])) for r in rows] == [
        (p["period"], p["total"]) for p in chart["over_time"]
    ]
    assert sum(int(r["total"]) for r in rows) == chart["total"]
    for status, count in chart["by_status"].items():
        assert sum(int(r[status]) for r in rows) == count
    for row in rows:
        assert row["from_utc"] == fields["from"] and row["to_exclusive_utc"] == fields["to"]
        assert row["calendar"] == cal and row["group_by"] == group
        assert row["period"].startswith("1405-" if cal == "jalali" else "2026-")
        assert row["time_zone"] == "Asia/Tehran"
        assert not any(field.startswith("guest") for field in row)


async def test_invalid_exports_do_not_expand_scope(
    as_user: Any, client: AsyncClient, platform: FakePlatform
) -> None:
    end = clock.now()
    fields = {
        "from": (end - timedelta(days=7)).isoformat(),
        "to": end.isoformat(),
        "group_by": "day",
    }
    for overrides in (
        {"from": None},
        {"to": None},
        {"from": "2026-01-01T00:00:00"},
        {"from": fields["to"]},
        {"from": (end - timedelta(days=401)).isoformat()},
        {"format": "json"},
        {"include_contact": True},
        {"status": ["cancelled"]},
    ):
        result = await client.post("/v1/exports", json={**fields, **overrides})
        assert result.status_code == 422, result.text
    as_user(LEILA)
    for payload in (fields, {"format": "csv"}):
        result = await client.post("/v1/exports", json=payload)
        assert result.status_code == 409, result.text
    assert not platform.files


async def test_local_midnight_and_empty_report(
    app: Any, client: AsyncClient, platform: FakePlatform
) -> None:
    """At Tehran midnight, March 21, 2026 is Saturday and the first day of 1405."""
    from datetime import UTC, datetime

    host = await onboard(client)
    event = await event_type(client)
    boundary = datetime(2026, 3, 20, 20, 30, tzinfo=UTC)
    async with system_session(app.state.sessionmaker) as session:
        for i, when in enumerate([boundary - timedelta(seconds=1), boundary]):
            session.add(
                Booking(
                    id=f"bkg_midnight_{i}",
                    tenant_id=ORG,
                    event_type_id=event["id"],
                    host_ids=[host["id"]],
                    start_at=when,
                    end_at=when + timedelta(minutes=30),
                    duration_min=30,
                    created_at=when - timedelta(days=1),
                )
            )
    fields = {
        "from": (boundary - timedelta(hours=1)).isoformat(),
        "to": (boundary + timedelta(hours=1)).isoformat(),
    }
    for group, cal, periods in [
        ("day", "jalali", ["1404-12-29", "1405-01-01"]),
        ("week", "gregorian", ["2026-03-14", "2026-03-21"]),
        ("week", "jalali", ["1404-12-23", "1405-01-01"]),
        ("month", "jalali", ["1404-12", "1405-01"]),
    ]:
        response = await client.get(
            "/v1/reports/overview", params={**fields, "group_by": group, "cal": cal}
        )
        assert response.status_code == 200
        assert [p["period"] for p in response.json()["over_time"]] == periods

    empty = await client.post(
        "/v1/exports",
        json={
            **fields,
            "from": (boundary + timedelta(seconds=1)).isoformat(),
            "group_by": "week",
        },
    )
    assert empty.status_code == 202
    (raw,) = platform.files.values()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    assert reader.fieldnames and "total" in reader.fieldnames and "period" in reader.fieldnames
    assert list(reader) == []

    # Existing integrations that omit grouping still receive booking-level data.
    plain = await client.post("/v1/exports", json=fields)
    assert plain.status_code == 202
    rows = list(csv.DictReader(io.StringIO(list(platform.files.values())[-1].decode("utf-8-sig"))))
    assert [row["booking_id"] for row in rows] == ["bkg_midnight_0", "bkg_midnight_1"]
