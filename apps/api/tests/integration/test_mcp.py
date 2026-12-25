"""The seven MCP tools: scopes, approvals for agents, the user as the only guest, no contacts."""

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from vaght_api import mcp as mcp_module
from vaght_api.platform.fake import FakePlatform
from vaght_api.platform.personas import KAVEH, LEILA, NEGAR, ORG, SAMAN

from .conftest import SAT, book, event_type, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
SCOPES = " ".join(
    [
        "vaght.availability:read",
        "vaght.bookings:read",
        "vaght.bookings:write",
        "vaght.event_types:read",
        "vaght.links:write",
    ]
)


def acting(agent: str | None, org: str | None, outside: bool = False) -> dict[str, Any]:
    """The claims of a token of Core's gateway: Resana's own assistant, or an app from outside."""
    if not agent:
        return {}
    chain = {"act": {"sub": "agt_app"}} if outside else {}
    who = {"sub": "resana-core", "agent": agent, **chain}
    client = "app_from_outside" if outside else "resana-core"
    return {"token_type": "exchanged", "azp": client, "org_id": org, "act": who}


class Mcp:
    def __init__(self, app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.claims: dict[str, Any] = {"sub": LEILA, "scope": SCOPES}

        async def decode(token: str) -> dict[str, Any]:
            return dict(self.claims)

        monkeypatch.setattr(mcp_module, "decode_token", decode)

    def act(
        self, sub: str, agent: str | None = None, scope: str = SCOPES, outside: bool = False
    ) -> None:
        self.claims = {"sub": sub, "scope": scope, **acting(agent, ORG, outside)}

    async def call(self, name: str, /, **arguments: Any) -> dict[str, Any]:
        async with AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://test"
        ) as http:
            response = await http.post(
                "/mcp/",
                headers={
                    "accept": "application/json, text/event-stream",
                    "content-type": "application/json",
                    "authorization": "Bearer t",
                    "x-resana-org": ORG,
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            )
        assert response.status_code == 200, response.text
        return dict(response.json()["result"])

    async def data(self, name: str, /, **arguments: Any) -> dict[str, Any]:
        result = await self.call(name, **arguments)
        assert not result["isError"], result
        return dict(result["structuredContent"])


@pytest.fixture
def mcp(app: Any, monkeypatch: pytest.MonkeyPatch) -> Mcp:
    return Mcp(app, monkeypatch)


async def page(client: AsyncClient, **extra: Any) -> dict[str, Any]:
    await onboard(client, "negar")
    return await event_type(client, "consult", min_notice_min=0, **extra)


async def test_find_availability_in_the_users_zone_without_reasons(
    client: AsyncClient, mcp: Mcp
) -> None:
    et = await page(client)
    out = await mcp.data(
        "find_availability",
        target={"username": "negar", "event_slug": "consult"},
        **{"from": f"{SAT}T00:00:00Z"},
        to=f"{SAT}T23:00:00Z",
        tz="Europe/Berlin",
    )
    assert (
        out["slots"][0]["local"] == "07:30"
        and out["slots"][0]["host_local"] == "09:00"
        and out["warnings"] == []
    )
    assert out["event_type_id"] == et["id"] and "reason" not in str(out)
    filtered = await mcp.data(
        "find_availability",
        target={"event_type_id": et["id"]},
        **{"from": f"{SAT}T00:00:00Z"},
        to=f"{SAT}T23:00:00Z",
        intersect_with_my_calendar=True,
    )
    assert filtered["warnings"] == ["my_calendar_not_connected"]


async def test_create_booking_by_an_agent_waits_for_approval_and_books_nothing(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    et = await page(client)
    start = (await slots(anon, et["id"]))[4]["start"]
    platform.policy = "approval"
    mcp.act(LEILA, agent="jooya")
    out = await mcp.data("create_booking", event_type_id=et["id"], start=start)
    assert out["status"] == "pending_approval" and out["approval_id"].startswith("apr_")
    asked = {"event_type_id": et["id"], "start": start}
    # exactly what arrived, without our defaults: Core compares it with what the person approved
    assert platform.approvals[0]["payload"] == asked == platform.policy_calls[-1]["arguments"]
    words = platform.approvals[0]["summary"]
    assert "۱۰:۰۰ تهران" in words and "60 دقیقه" in words and "نام، ایمیل" in words
    assert start in [s["start"] for s in await slots(anon, et["id"])]  # nothing was booked
    # approved: the gateway calls again and the policy says allow
    platform.policy = "allow"
    booked = await mcp.data("create_booking", event_type_id=et["id"], start=start, answers={})
    assert (
        booked["status"] == "booked"
        and "manage_url" not in str(booked)
        and "phone" not in str(booked)
    )
    detail = (await client.get(f"/v1/bookings/{booked['booking_id']}")).json()
    assert (
        detail["source"] == "mcp"
        and detail["agent_run_id"] == "jooya"
        and detail["guest"]["name"] == "لیلا رضایی"
    )


async def test_a_paid_event_type_needs_a_human_and_a_closed_door_stays_closed(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, app: Any
) -> None:
    et = await page(client)
    from sqlalchemy import update

    from vaght_api.db import system_session
    from vaght_api.models.booking import EventType

    async with system_session(app.state.sessionmaker) as session:
        await session.execute(
            update(EventType).values(price={"amount": 15000000, "currency": "IRR"})
        )
    start = (await slots(anon, et["id"]))[0]["start"]
    mcp.act(LEILA, agent="jooya")
    paid = await mcp.data("create_booking", event_type_id=et["id"], start=start)
    assert paid["status"] == "requires_human"
    async with system_session(app.state.sessionmaker) as session:
        await session.execute(update(EventType).values(price=None))
    assert (
        await client.patch(
            f"/v1/event-types/{et['id']}",
            json={"allow_agent_bookings": False},
            headers={"If-Match": '"1"'},
        )
    ).status_code == 200
    res = await mcp.call("create_booking", event_type_id=et["id"], start=start)
    assert res["isError"] and "agent-bookings-disabled" in res["content"][0]["text"]


async def test_the_guest_is_always_the_user_and_list_bookings_hides_contacts(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp
) -> None:
    et = await page(client)
    start = (await slots(anon, et["id"]))[2]["start"]
    mcp.act(LEILA)  # a person using the tool directly, not an agent
    booked = await mcp.data("create_booking", event_type_id=et["id"], start=start)
    mine = await mcp.data("list_bookings", role="guest", to="2026-12-01T00:00:00Z")
    assert [b["booking_id"] for b in mine["items"]] == [booked["booking_id"]]
    item = mine["items"][0]
    assert (
        item["counterpart_display_name"] == "نگار احمدی"
        and "phone" not in str(item)
        and "email" not in str(item)
    )
    mcp.act(NEGAR)  # the host's own view of the same meeting
    hosted = await mcp.data("list_bookings", role="host", to="2026-12-01T00:00:00Z")
    assert (
        hosted["items"][0]["counterpart_display_name"] == "لیلا رضایی"
        and hosted["items"][0]["role"] == "host"
    )
    mcp.act(KAVEH)  # somebody else cannot touch the booking
    res = await mcp.call("cancel_booking", booking_id=booked["booking_id"], reason_code="other")
    assert res["isError"] and "not-found" in res["content"][0]["text"]


async def test_reschedule_and_cancel_through_the_tools(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    et = await page(client)
    times = await slots(anon, et["id"])
    mcp.act(LEILA)
    booked = await mcp.data("create_booking", event_type_id=et["id"], start=times[2]["start"])
    platform.policy = "approval"
    mcp.act(LEILA, agent="jooya")
    pending = await mcp.data(
        "reschedule_booking", booking_id=booked["booking_id"], new_start=times[10]["start"]
    )
    assert pending["status"] == "pending_approval" and platform.approvals[-1]["payload"] == {
        "booking_id": booked["booking_id"],
        "new_start": times[10]["start"],
    }
    platform.policy = "allow"
    moved = await mcp.data(
        "reschedule_booking", booking_id=booked["booking_id"], new_start=times[10]["start"]
    )
    assert moved["status"] == "rescheduled" and moved["previous_booking_id"] == booked["booking_id"]
    cancelled = await mcp.data(
        "cancel_booking", booking_id=moved["booking_id"], reason_code="conflict"
    )
    assert cancelled["status"] == "cancelled"
    assert times[10]["start"] in [s["start"] for s in await slots(anon, et["id"])]


async def test_list_event_types_and_scheduling_links_return_the_reference_unchanged(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, as_user
) -> None:
    et = await page(client)
    mcp.act(LEILA)
    listed = await mcp.data("list_event_types", username="negar")
    assert (
        listed["event_types"][0]["id"] == et["id"]
        and listed["event_types"][0]["allow_agent_bookings"] is True
    )
    nobody = await mcp.call(
        "list_event_types"
    )  # an assistant looks for its own person's types here
    assert nobody["isError"] and "list_my_event_types" in nobody["content"][0]["text"]
    mcp.act(NEGAR)
    made = await mcp.data(
        "create_scheduling_link",
        event_type_id=et["id"],
        holds={"count": 3, "ttl_hours": 24},
        external_ref="kadr:app_42",
        prefill={"name": "کاندید"},
    )
    assert (
        made["external_ref"] == "kadr:app_42"
        and made["url"].startswith("https://vaght.resana.ai/l/")
        and len(made["holds"]) == 3
    )
    links = (
        await client.get("/v1/scheduling-links", params={"external_ref": "kadr:app_42"})
    ).json()["items"]
    assert [x["id"] for x in links] == [made["link_id"]]
    mcp.act(LEILA)  # not the owner, not a coordinator
    res = await mcp.call("create_scheduling_link", event_type_id=et["id"])
    assert res["isError"] and "forbidden" in res["content"][0]["text"]
    mcp.act(NEGAR, scope="vaght.availability:read")
    res = await mcp.call("create_scheduling_link", event_type_id=et["id"])
    assert res["isError"] and "insufficient-scope" in res["content"][0]["text"]
    _ = (SAMAN, as_user)


async def test_the_tools_answer_to_from_not_from_underscore(app: Any, mcp: Mcp) -> None:
    """The spec's argument is ``from``: the schema Core's gateway publishes must say so."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        listed = await http.post(
            "/mcp/",
            headers={
                "accept": "application/json, text/event-stream",
                "content-type": "application/json",
                "authorization": "Bearer t",
                "x-resana-org": ORG,
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
    tools = {t["name"]: t for t in listed.json()["result"]["tools"]}
    for name in ("find_availability", "list_bookings"):
        assert "from" in tools[name]["inputSchema"]["properties"], name
        assert "from_" not in tools[name]["inputSchema"]["properties"], name


async def test_external_ref_goes_in_and_comes_back_on_every_tool_and_the_event(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    """Separ, Kadr, Niroo and Pazira correlate a meeting with their own record by this string."""
    et = await page(client)
    found = await slots(anon, et["id"])
    mcp.act(LEILA, agent="jooya")
    booked = await mcp.data(
        "create_booking",
        event_type_id=et["id"],
        start=found[4]["start"],
        external_ref="separ:consultation_7",
    )
    assert booked["external_ref"] == "separ:consultation_7"
    listed = await mcp.data("list_bookings", role="guest", to="2026-12-01T00:00:00Z")
    assert [b["external_ref"] for b in listed["items"]] == ["separ:consultation_7"]
    detail = (await client.get(f"/v1/bookings/{booked['booking_id']}")).json()
    assert detail["external_ref"] == "separ:consultation_7"
    by_ref = (
        await client.get("/v1/bookings", params={"external_ref": "separ:consultation_7"})
    ).json()
    assert [b["id"] for b in by_ref["items"]] == [booked["booking_id"]]
    moved = await mcp.data(
        "reschedule_booking", booking_id=booked["booking_id"], new_start=found[-1]["start"]
    )
    assert moved["external_ref"] == "separ:consultation_7"  # the chain keeps it
    cancelled = await mcp.data(
        "cancel_booking", booking_id=moved["booking_id"], reason_code="other"
    )
    assert cancelled["external_ref"] == "separ:consultation_7"


async def test_more_free_times_than_one_answer_holds_are_counted_and_can_be_reached(
    client: AsyncClient, mcp: Mcp, monkeypatch: pytest.MonkeyPatch
) -> None:
    et = await page(client)
    asked = {"target": {"event_type_id": et["id"]}, "to": f"{SAT}T23:00:00Z"}
    start = {"from": f"{SAT}T00:00:00Z"}
    everything = await mcp.data("find_availability", **asked, **start)
    times = [s["start"] for s in everything["slots"]]
    assert everything["shown"] == f"{len(times)} of {len(times)}"
    assert everything["more_from"] is None and len(times) > 3
    monkeypatch.setattr("vaght_api.mcp.tools.SLOTS", 3)
    first = await mcp.data("find_availability", **asked, **start)
    assert first["shown"] == f"3 of {len(times)}"
    then = await mcp.data("find_availability", **asked, **{"from": first["more_from"]})
    assert [s["start"] for s in first["slots"] + then["slots"]] == times[:6]


async def test_more_meetings_than_the_limit_are_counted_and_come_page_by_page(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp
) -> None:
    et = await page(client)
    # Adjacent starts can overlap a 60-minute appointment. Refresh the host's
    # availability after each booking, independent of the configured slot step.
    for _ in range(3):
        free = await slots(anon, et["id"])
        response = await book(anon, et["id"], free[0]["start"])
        assert response.status_code == 201, response.text
    mcp.act(NEGAR)
    asked: dict[str, Any] = {"role": "host", "to": "2026-12-01T00:00:00Z", "limit": 2}
    one = await mcp.data("list_bookings", **asked)
    assert one["shown"] == "1-2 of 3" and one["next_page"] == 2 and len(one["items"]) == 2
    two = await mcp.data("list_bookings", **asked, page=2)
    assert two["shown"] == "3-3 of 3" and two["next_page"] is None
    assert len({b["booking_id"] for b in one["items"] + two["items"]}) == 3


async def test_length_and_place_are_asked_for_and_the_card_shows_the_chosen_place(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    et = await page(
        client,
        durations=[30, 60],
        locations=[
            {"kind": "custom", "label": "لینک", "url": "https://meet.example/negar"},
            {"kind": "in_person", "address": "خیابان آزادی"},
        ],
    )
    start = (await slots(anon, et["id"]))[0]["start"]
    asked = {"event_type_id": et["id"], "start": start}
    platform.policy = "approval"
    mcp.act(LEILA, agent="jooya")
    length = await mcp.call("create_booking", **asked)
    assert length["isError"] and "send duration_min" in length["content"][0]["text"]
    place = await mcp.call("create_booking", **asked, duration_min=60)
    assert place["isError"] and "send location_choice" in place["content"][0]["text"]
    assert platform.approvals == []
    chosen = {**asked, "duration_min": 60, "location_choice": "in_person"}
    assert (await mcp.data("create_booking", **chosen))["status"] == "pending_approval"
    assert "60 دقیقه" in platform.approvals[0]["summary"]
