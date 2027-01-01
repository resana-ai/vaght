"""A tool of ``mcp/actions.py`` is the page's own route: one that acts, one refused for a person
without the right, one that waits for approval, one that only returns the page."""

from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient

from vaght_api import ratelimit, security
from vaght_api.platform.fake import FakePlatform
from vaght_api.platform.personas import NEGAR, SAMAN

from .conftest import SAT, book, event_type, onboard, slots
from .test_mcp import SCOPES, Mcp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
ALL = (
    f"{SCOPES} vaght.event_types:write vaght.schedules:read vaght.schedules:write vaght.teams:write"
)


@pytest.fixture
def mcp(app: Any, client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> Mcp:
    helper = Mcp(app, monkeypatch)
    person = app.dependency_overrides[security.current_principal]
    # ``client`` is the person in their browser; a route behind a tool sees the tool's own caller
    app.dependency_overrides[security.current_principal] = lambda: (
        security.CLEARED.get() or person()
    )
    helper.act(NEGAR, agent="hamyar", scope=ALL)
    return helper


def text(result: dict[str, Any]) -> str:
    return str(result["content"][0]["text"])


async def test_a_write_acts_with_the_persons_right_and_says_how_to_undo_it(
    client: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    await onboard(client)
    made = await mcp.data("create_event_type", slug="screen", title="گفت‌وگوی اول", durations=[30])
    assert made["status"] == "ok" and made["result"]["status"] == "hidden" and made["undo"]
    hours = (await mcp.data("list_working_hours"))["result"]["items"][0]
    out = await mcp.data("update_working_hours", schedule_id=hours["id"], name="ساعت‌های پاییز")
    assert out["result"]["name"] == "ساعت‌های پاییز" and out["before"] == {"name": hours["name"]}
    assert out["link"].endswith("/app/availability")
    off = await mcp.data("set_day_hours", schedule_id=hours["id"], day=SAT, kind="closed")
    assert off["status"] == "ok" and platform.approvals == []
    refused = await mcp.call("update_working_hours", schedule_id=hours["id"])
    assert refused["isError"] and "at least one thing" in text(refused)


async def test_booking_page_receipt_only_echoes_edited_fields(
    client: AsyncClient, mcp: Mcp
) -> None:
    original = await onboard(client, headline="Morning availability")
    out = await mcp.data("update_booking_page", headline="Afternoon availability")
    assert out["result"] == {
        "id": original["id"],
        "status": original["status"],
        "version": original["version"] + 1,
        "headline": "Afternoon availability",
    }
    assert out["before"] == {"headline": original["headline"]}
    assert original["user_id"] not in str(out) and original["display_name"] not in str(out)
    profile = (await client.get("/v1/host")).json()
    assert profile["headline"] == out["result"]["headline"]
    assert profile["user_id"] == original["user_id"]


async def test_an_outward_action_waits_for_the_person_and_then_acts(
    client: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    await onboard(client)
    made = await mcp.data("create_event_type", slug="screen", title="گفت‌وگو", durations=[30])
    kind = made["result"]["id"]
    platform.policy = "approval"
    waiting = await mcp.data("publish_event_type", event_type_id=kind)
    assert waiting["status"] == "pending_approval" and waiting["approval_id"]
    assert (
        platform.approvals[-1]["payload"]
        == {"event_type_id": kind}
        == platform.policy_calls[-1]["arguments"]
    )
    assert (await client.get(f"/v1/event-types/{kind}")).json()["status"] == "hidden"
    platform.policy = "allow"
    assert (await mcp.data("publish_event_type", event_type_id=kind))["status"] == "ok"
    assert (await client.get(f"/v1/event-types/{kind}")).json()["status"] == "active"


async def test_a_route_for_people_answers_an_agent_with_the_page_and_the_person_with_the_result(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client, min_notice_min=0)
    start = (await slots(anon, et["id"]))[0]["start"]
    assert (await book(anon, et["id"], start)).status_code == 201
    listed = (await mcp.data("list_team_bookings"))["result"]["items"]
    booking = listed[0]["id"]
    assert listed[0]["page"].endswith(f"/app/bookings/{booking}") and "0935" not in str(listed)
    agent = await mcp.data("approve_booking", booking_id=booking)  # not part of the owner's yes
    assert agent["status"] == "requires_human" and agent["link"].endswith(booking)
    assert platform.approvals == []
    mcp.act(NEGAR, scope=ALL)
    done = await mcp.data("cancel_hosted_booking", booking_id=booking, reason_code="conflict")
    assert done["status"] == "ok" and done["changed"].startswith("Cancel a meeting")
    assert (await client.get(f"/v1/bookings/{booking}")).json()["status"] == "cancelled"


async def test_a_critical_action_only_returns_the_page(client: AsyncClient, mcp: Mcp) -> None:
    await onboard(client)
    out = await mcp.data("change_page_address", username="negar2")
    assert out["status"] == "requires_human" and out["link"].endswith("/app/settings")
    assert out["to_fill_in"] == {"username": "negar2"}
    assert (await client.get("/v1/host")).json()["username"] == "negar"


async def test_no_right_no_scope_and_no_gate_mean_no(
    client: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client)
    mcp.act(SAMAN, agent="hamyar", scope=ALL)  # another person of another place
    other = await mcp.call("publish_event_type", event_type_id=et["id"])
    assert other["isError"] and "Nothing was changed" in text(other)
    mcp.act(NEGAR, agent="hamyar", scope=SCOPES)
    missing = await mcp.call("create_event_type", slug="x-one", title="Intro call")
    assert missing["isError"] and "vaght.event_types:write" in text(missing)
    # an agent that calls the route itself, without a tool and its gate, is refused as before
    mcp.act(NEGAR, agent="hamyar", scope=ALL)
    platform.policy = "deny"
    denied = await mcp.call("publish_event_type", event_type_id=et["id"])
    assert denied["isError"] and "autonomy" in text(denied)


async def test_an_agent_without_a_tool_is_still_refused(
    app: Any, client: AsyncClient, mcp: Mcp, monkeypatch: pytest.MonkeyPatch
) -> None:
    await onboard(client)

    async def decode(token: str) -> dict[str, Any]:
        return dict(mcp.claims)

    monkeypatch.setattr(security, "decode_token", decode)
    app.dependency_overrides.pop(security.current_principal)
    direct = await client.patch(
        "/v1/host/settings",
        json={"daily_digest_at": None},
        headers={"authorization": "Bearer t", "if-match": '"1"'},
    )
    assert direct.status_code == 403 and "insufficient-scope" in direct.text
    # a scope agents may hold does not open a person's route either
    late = await client.post(
        "/v1/bookings/bkg_x/cancel",
        json={"reason_code": "conflict"},
        headers={"authorization": "Bearer t"},
    )
    assert late.status_code == 403 and "human-action-required" in late.text


async def test_the_tools_have_their_own_limit(
    client: AsyncClient, mcp: Mcp, monkeypatch: pytest.MonkeyPatch
) -> None:
    await onboard(client)
    # Keep the fixed window independent of runner speed and the start of the next minute.
    # Only this module reads the controlled clock. The counter still uses PostgreSQL.
    second = 1_800_000_059
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(time=lambda: second))
    codes = [(await mcp.call("get_booking_page"))["isError"] for _ in range(61)]
    assert not any(codes[:60])
    assert codes[60]
    second += 1
    assert not (await mcp.call("get_booking_page"))["isError"]


async def test_our_assistant_cancels_a_hosted_meeting_only_after_the_yes_and_an_app_never(
    client: AsyncClient, anon: AsyncClient, mcp: Mcp, platform: FakePlatform
) -> None:
    await onboard(client)
    et = await event_type(client, min_notice_min=0)
    start = (await slots(anon, et["id"]))[0]["start"]
    assert (await book(anon, et["id"], start)).status_code == 201
    booking = (await mcp.data("list_team_bookings"))["result"]["items"][0]["id"]
    asked = {"booking_id": booking, "reason_code": "conflict"}
    mcp.act(NEGAR, agent="app", scope=ALL, outside=True)
    refused = await mcp.call("cancel_hosted_booking", **asked)
    assert refused["isError"] and "own assistant" in text(refused) and booking in text(refused)
    closed = await mcp.call("list_working_hours")
    assert closed["isError"] and "own assistant" in text(closed)
    mcp.act(NEGAR, agent="hamyar", scope=ALL)
    platform.policy = "approval"
    waiting = await mcp.data("cancel_hosted_booking", **asked)
    assert waiting["status"] == "pending_approval" and platform.approvals[-1]["payload"] == asked
    assert (await client.get(f"/v1/bookings/{booking}")).json()["status"] == "confirmed"
    platform.policy = "allow"
    done = await mcp.data("cancel_hosted_booking", **asked)
    assert done["status"] == "ok"
    assert (await client.get(f"/v1/bookings/{booking}")).json()["status"] == "cancelled"


async def test_a_closed_part_names_the_page(client: AsyncClient, mcp: Mcp) -> None:
    await onboard(client)
    mcp.act(NEGAR, agent="hamyar", scope=ALL.replace(" vaght.teams:write", ""))
    pools = await mcp.call("list_pools")
    assert pools["isError"] and "/app/team/pools" in text(pools)


async def test_a_day_keeps_its_note_and_hours_keep_what_nobody_mentioned(
    client: AsyncClient, mcp: Mcp
) -> None:
    await onboard(client)
    hours = (await mcp.data("list_working_hours"))["result"]["items"][0]
    day = {"schedule_id": hours["id"], "day": SAT}
    await mcp.data("set_day_hours", **day, kind="closed", note="سفر")
    await mcp.data(
        "set_day_hours", **day, kind="replace", intervals=[{"start": "10:00", "end": "12:00"}]
    )
    await mcp.data("update_working_hours", schedule_id=hours["id"], name="پاییز")
    after = (await mcp.data("list_working_hours"))["result"]["items"][0]
    assert after["overrides"][0]["note"] == "سفر" and after["overrides"][0]["kind"] == "replace"
    for kept in ("time_zone", "rules", "region", "respect_holidays", "closure_scopes"):
        assert after[kept] == hours[kept], kept
    silent = await mcp.call("create_working_hours", name="بدون ساعت")
    assert silent["isError"] and "time_zone" in text(silent) and "rules" in text(silent)
