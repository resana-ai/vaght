"""The bookings and meeting types are searched, filtered, sorted and counted over the whole stock, not over one page:
a record behind 130 others is found in every spelling, by its own organisation only."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.models.booking import Booking, EventType, Guest
from vaght_api.platform.personas import LEILA, NEGAR, ORG

from .conftest import event_type, onboard
from .test_agent_actions import mcp  # noqa: F401 - fixture
from .test_mcp import Mcp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
OLD = datetime(2026, 1, 1, tzinfo=UTC)
# one record, typed as people type: half-space or none, Arabic letters, Persian digits, a part of a word
SPELLINGS = (
    "نرم‌افزار",
    "نرم افزار",
    "نرمافزار",
    "ارشد نرم",
    "react",
    "REACT 12",
    "ری‌اکت ۱۲",
    "كارشناس",
    "افزا",
    "رے‌اکت ١٢",
    "ک\u0670ار\u06d6شناس",
    "cv ۴۲",
)
TITLE = "کارشناس ارشد نرم‌افزار React ری‌اکت ۱۲ ＣＶ４２"


async def every_page(client: AsyncClient, path: str, **params: Any) -> list[dict[str, Any]]:
    """All rows by following the cursor; every page but the last is full."""
    rows: list[dict[str, Any]] = []
    cursor = None
    while True:
        query = {**params, "limit": 50} | ({"cursor": cursor} if cursor else {})
        response = await client.get(path, params=query)
        assert response.status_code == 200, response.text
        page = response.json()
        rows += page["items"]
        cursor = page["next_cursor"]
        if cursor is None:
            assert page["total"] == len(rows) == len({r["id"] for r in rows})
            return rows
        assert len(page["items"]) == 50


async def refused(client: AsyncClient, path: str) -> None:
    """Odd input is an empty result or a clear refusal, never a fault of the server."""
    for q in ("%", "_", "\\", "'; --", "\x00", "\u200c", "((", "😀", " "):
        assert (await client.get(path, params={"q": q})).status_code in (200, 400, 422), q
    for cursor in ("x", "W10", "WyJhIiwxLCJiIl0", "٣"):
        assert (await client.get(path, params={"cursor": cursor})).status_code == 400, cursor


async def test_tied_long_persian_titles_page_without_lost_rows(
    client: AsyncClient, app: Any, stock: dict[str, Any]
) -> None:
    async with system_session(app.state.sessionmaker) as session:
        for key in ("evt_001", "evt_002"):
            row = await session.get(EventType, key)
            assert row is not None
            row.title = "مدیریت محصول " * 7

    params = {"q": "مديريت محصول", "limit": "1", "sort": "title"}
    first = (await client.get("/v1/event-types", params=params)).json()
    assert first["total"] == 2
    assert [item["id"] for item in first["items"]] == ["evt_001"]
    second = (
        await client.get("/v1/event-types", params={**params, "cursor": first["next_cursor"]})
    ).json()
    assert second["total"] == 2 and second["next_cursor"] is None
    assert [item["id"] for item in second["items"]] == ["evt_002"]


@pytest.fixture
async def stock(client: AsyncClient, app: Any) -> dict[str, Any]:
    host = await onboard(client)
    plain, special = await event_type(client), await event_type(client, "react", title=TITLE)
    now = clock.now()
    async with system_session(app.state.sessionmaker) as session:
        for n in range(131):
            start = now + timedelta(
                days=200 - n, hours=1
            )  # the oldest booking is the last to happen
            minutes = 30 if n % 2 else 60
            session.add(
                Booking(
                    id=f"bkg_{n:03d}",
                    tenant_id=ORG,
                    event_type_id=(special if n == 0 else plain)["id"],
                    host_ids=[host["id"]],
                    start_at=start,
                    end_at=start + timedelta(minutes=minutes),
                    duration_min=minutes,
                    location_kind="phone" if n % 3 else "jitsi",
                    conflict_noticed=n % 10 == 0,
                    external_ref=f"K-{n:03d}",
                    created_at=OLD + timedelta(hours=n),
                )
            )
            session.add(
                EventType(
                    id=f"evt_{n:03d}",
                    tenant_id=ORG,
                    owner_kind="host",
                    host_id=host["id"],
                    slug=f"s-{n:03d}",
                    title=f"گفت‌وگو {n:03d}",
                    durations=[45] if n % 2 else [30, 60],
                    created_at=OLD + timedelta(hours=n),
                )
            )
        await session.flush()
        for n in range(131):
            name = "آرش رضایی" if n == 0 else f"مهمان {n:03d}"
            session.add(
                Guest(
                    id=f"gst_{n:03d}",
                    tenant_id=ORG,
                    booking_id=f"bkg_{n:03d}",
                    name=name,
                    manage_token_hash=f"h{n}",
                )
            )
    return host


async def test_a_booking_behind_130_others_is_found(
    client: AsyncClient, stock: dict[str, Any], as_user: Any
) -> None:
    path = "/v1/bookings"
    for q in (*SPELLINGS, "ارش", "آرش رضايي", "k-000", "K-۰۰۰", "ارش react"):
        found = (await client.get(path, params={"q": q})).json()
        assert [r["id"] for r in found["items"]] == ["bkg_000"] and found["total"] == 1, q
    await refused(client, path)
    as_user(LEILA)  # another member of the same organisation: neither rows nor a number
    assert (await client.get(path, params={"q": "react"})).json()["total"] == 0


async def test_the_next_meeting_comes_first_on_every_page(
    client: AsyncClient, stock: dict[str, Any]
) -> None:
    path = "/v1/bookings"
    rows = await every_page(client, path, sort="start", status="confirmed,pending_approval")
    starts = [r["start"] for r in rows]
    assert len(rows) == 131 and starts == sorted(starts) and rows[-1]["id"] == "bkg_000"
    some = await every_page(
        client, path, location="jitsi", conflict="true", max_minutes=60, sort="-duration"
    )
    assert {r["id"] for r in some} == {f"bkg_{n:03d}" for n in range(0, 131, 30)}


async def test_meeting_types_are_searched_over_all_pages(
    client: AsyncClient, stock: dict[str, Any]
) -> None:
    path = "/v1/event-types"
    for q in ("گفت و گو 007", "گفتوگو ۰۰۷", "s-007"):
        found = (await client.get(path, params={"q": q})).json()
        assert [r["id"] for r in found["items"]] == ["evt_007"] and found["total"] == 1, q
    long = await every_page(client, path, minutes=45, sort="title")
    assert len(long) == 65 and all(45 in r["durations"] for r in long)
    await refused(client, path)


async def test_the_search_over_all_products_finds_what_this_person_may_open(
    client: AsyncClient,
    stock: dict[str, Any],
    mcp: Mcp,  # noqa: F811
    as_user: Any,
) -> None:
    async def search(q: str, **more: Any) -> dict[str, Any]:
        return await mcp.data("search_records", q=q, **more)

    both = "vaght.bookings:read vaght.event_types:read"
    as_user(NEGAR)
    mcp.act(NEGAR, agent="resana.search", scope=both)
    for q in (*SPELLINGS, "آرش رضايي"):
        found = await search(q)
        assert found["items"][0]["id"] == "bkg_000", q
    one = (await search("رضایی react"))["items"]
    assert [i["id"] for i in one] == ["bkg_000"]
    assert one[0]["kind"] == "booking" and one[0]["title"] == TITLE and "آرش" in one[0]["note"]
    assert one[0]["url"].endswith("/app/bookings/bkg_000")
    assert (await client.get("/v1/bookings/bkg_000")).status_code == 200
    kinds = await search("react")  # the meeting and its meeting type
    assert kinds["total"] == 2 and {i["kind"] for i in kinds["items"]} == {"booking", "event_type"}
    many = await search("گفت‌وگو", limit=5)
    assert many["total"] == 131 and len(many["items"]) == 5
    nothing = {"total": 0, "items": []}
    assert await search("آرش قناری") == nothing
    assert await search("\u200c\u200c") == nothing  # no letter at all is not "everything"
    mcp.act(NEGAR, agent="resana.search", scope="vaght.event_types:read")
    assert {i["kind"] for i in (await search("react"))["items"]} == {"event_type"}
    mcp.act(NEGAR, agent="resana.search", scope="vaght.links:write")
    assert await search("react") == nothing
    as_user(LEILA)
    mcp.act(LEILA, agent="resana.search", scope=both)  # a colleague: not the host's own meetings
    assert await search("react") == nothing
