"""Every tool of ``mcp/actions.py`` is called once with valid values and reaches a real route.

A tool that names a route which is not there, or sends it something it cannot read, looks fine until
a person asks for it. ``STEPS`` are valid calls that must succeed, in this order. ``UNKNOWN`` are
tools whose thing only a longer story makes (another test has it): they get valid values and an id
that does not exist, and the route must answer that there is no such thing.
"""

import re
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from httpx import AsyncClient

from vaght_api import security
from vaght_api.mcp import Authority, registry
from vaght_api.mcp.actions import ACTIONS
from vaght_api.mcp.registry import REQUIRED, _versioned, inputs, routes
from vaght_api.platform.personas import NEGAR
from vaght_api.services import plans

from .conftest import SAT, book, connect_test_calendar, event_type, slots
from .test_mcp import Mcp
from .test_teams import team  # noqa: F401 - fixture

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def CURRENT(action: Any) -> str | None:  # noqa: N802
    return action.current


NONE = "x_none"
EARLIER = {"create_booking_page"}  # called while the test is prepared
STEPS: list[tuple[str, dict[str, Any], str]] = [
    ("update_booking_page", {"headline": "گفت‌وگوی کوتاه"}, ""),
    ("create_event_type", {"slug": "screen", "title": "گفت‌وگوی اول", "durations": [30]}, "kind:id"),
    ("get_event_type", {"event_type_id": "$kind"}, ""),
    ("update_event_type", {"event_type_id": "$kind", "title": "گفت‌وگوی کوتاه"}, ""),
    ("publish_event_type", {"event_type_id": "$kind"}, ""),
    ("hide_event_type", {"event_type_id": "$kind"}, ""),
    ("duplicate_event_type", {"event_type_id": "$kind"}, ""),
    ("archive_event_type", {"event_type_id": "$kind"}, ""),
    ("create_embed", {"event_type_id": "$open"}, "embed:id"),
    ("update_embed", {"embed_id": "$embed", "theme": {"mode": "dark"}}, ""),
    (
        "create_working_hours",
        {"name": "پاییز", "time_zone": "Asia/Tehran", "rules": []},
        "hours:id",
    ),
    ("update_working_hours", {"schedule_id": "$hours", "name": "زمستان"}, ""),
    ("set_day_hours", {"schedule_id": "$hours", "day": SAT, "kind": "closed"}, ""),
    ("clear_day_hours", {"schedule_id": "$hours", "day": SAT}, ""),
    ("explain_unavailable_time", {"event_type_id": "$open", "start": "$t7"}, ""),
    ("find_common_time", {"duration_min": 30, "from_": "$t0", "to": "$t7", "hosts": ["$me"]}, ""),
    ("update_meeting_settings", {"max_per_day": 6}, ""),
    ("update_calendar", {"link_id": "$calendar", "label": "کار"}, ""),
    ("check_calendar", {"link_id": "$calendar"}, ""),
    ("sync_calendar", {"link_id": "$calendar"}, ""),
    (
        "add_booking_for_guest",
        {
            "event_type_id": "$open",
            "start": "$t0",
            "guest_name": "سامان احمدی",
            "guest_phone": "09351112233",
        },
        "",
    ),
    ("get_booking", {"booking_id": "$b1"}, ""),
    ("cancel_hosted_booking", {"booking_id": "$b2"}, ""),
    ("reschedule_hosted_booking", {"booking_id": "$b1", "start": "$t4"}, "moved:id"),
    ("ask_guest_to_reschedule", {"booking_id": "$moved"}, ""),
    ("hold_time", {"event_type_id": "$open", "start": "$t6"}, "hold:id"),
    ("extend_held_time", {"hold_id": "$hold", "extend_hours": 5}, ""),
    ("release_held_time", {"hold_id": "$hold"}, ""),
    ("get_scheduling_link", {"link_id": "$link"}, ""),
    (
        "send_scheduling_link",
        {"link_id": "$link", "channel": "email", "to": "guest@example.com"},
        "",
    ),
    ("revoke_scheduling_link", {"link_id": "$link"}, ""),
    ("get_pool", {"pool_id": "$pool"}, ""),
    ("update_pool", {"pool_id": "$pool", "name": "گروه مصاحبه"}, ""),
    ("create_pool", {"name": "گروه دوم"}, "pool2:id"),
    ("add_pool_member", {"pool_id": "$pool2", "host_id": "$me"}, ""),
    ("update_pool_member", {"pool_id": "$pool2", "host_id": "$me", "weight": 2}, ""),
    ("get_pool_fairness", {"pool_id": "$pool"}, ""),
    ("remove_pool_member", {"pool_id": "$pool2", "host_id": "$me"}, ""),
    ("add_company_closure", {"dates": ["2026-11-01"], "title": "گردهمایی"}, "closed:id"),
    ("remove_company_closure", {"closure_id": "$closed"}, ""),
]
UNKNOWN: dict[str, dict[str, Any]] = {
    "reassign_booking": {"booking_id": NONE, "from_host_id": NONE, "to_host_id": None},
    "approve_booking": {"booking_id": NONE},
    "reject_booking": {"booking_id": NONE},
    "mark_no_show": {"booking_id": NONE},
    "undo_no_show": {"booking_id": NONE},
    "mark_attended": {"booking_id": NONE},
    "get_closure_impact": {"closure_id": NONE},
    "move_meetings_of_closure": {"closure_id": NONE},
    "resolve_notice": {"notice_id": NONE},
}


async def test_a_change_can_read_the_item_it_changes() -> None:
    """``If-Match`` needs the version, so the address it is read from must exist."""
    for action in ACTIONS:
        method, path = action.route.split(" ")
        if _versioned(routes()[action.route]):
            source = re.sub(r"{\w+}", "{}", f"GET {CURRENT(action) or path}")
            assert source in {re.sub(r"{\w+}", "{}", name) for name in routes()}, action.name


def _fill(value: Any, known: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {key: _fill(one, known) for key, one in value.items()}
    if isinstance(value, list):
        return [_fill(one, known) for one in value]
    return known[value[1:]] if isinstance(value, str) and value.startswith("$") else value


async def walk(call: Callable[..., Awaitable[dict[str, Any]]], known: dict[str, Any]) -> None:
    page = {
        a.name
        for a in ACTIONS
        if a.authority is Authority.CRITICAL and not getattr(a, "after_yes", False)
    }
    named = {step[0] for step in STEPS} | set(UNKNOWN) | EARLIER
    plain = [
        (action.name, {}, "")
        for action in ACTIONS
        if action.name not in named
        and (action.name in page or not any(f.default is REQUIRED for f in inputs(action)))
    ]
    left = {a.name for a in ACTIONS} - named - {name for name, _, _ in plain}
    assert not left, f"no valid call for {sorted(left)}"
    wrong: dict[str, str] = {}
    for name, given, keep in [
        *STEPS,
        *((name, args, "") for name, args in UNKNOWN.items()),
        *plain,
    ]:
        if name in page:
            continue  # it never acts: test_a_critical_action_only_returns_the_page
        try:
            answer = await call(name, **_fill(given, known))
        except KeyError as exc:
            wrong[name] = f"an earlier call did not give {exc}"
            continue
        said = str(answer["content"][0]["text"]) if answer.get("content") else ""
        if name in UNKNOWN:
            if not answer.get("isError") or not re.search(r"\bnot-found\b|-not-found:", said):
                wrong[name] = f"expected no such thing: {said[:300]}"
        elif answer.get("isError"):
            wrong[name] = said[:300]
        elif (done := answer["structuredContent"]).get("status") != "ok":
            wrong[name] = str(done)[:300]
        elif keep:
            found = done["result"]
            for part in keep.split(":", 1)[1].split("."):
                found = found[int(part)] if isinstance(found, list) else found[part]
            known[keep.split(":", 1)[0]] = found
    assert not wrong, "\n" + "\n".join(f"{name}: {why}" for name, why in wrong.items())


async def test_every_tool_reaches_its_route_with_valid_values(
    app: Any,
    client: AsyncClient,
    anon: AsyncClient,
    team: dict[str, Any],  # noqa: F811
    as_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def unlimited(*_: Any) -> None: ...

    monkeypatch.setattr(registry, "count_call", unlimited)
    mcp = Mcp(app, monkeypatch)
    person = app.dependency_overrides[security.current_principal]
    app.dependency_overrides[security.current_principal] = lambda: (
        security.CLEARED.get() or person()
    )
    mcp.act(NEGAR, scope=" ".join(sorted({action.scope for action in ACTIONS})))
    known: dict[str, Any] = {"pool": team["pool"]["id"]}
    monkeypatch.setitem(plans.FREE_DEFAULTS, "schedules", 3)
    as_user(NEGAR)
    known["me"] = (
        await mcp.data(
            "create_booking_page",
            username="negar",
            display_name="نگار احمدی",
            time_zone="Asia/Tehran",
        )
    )["result"]["id"]
    known["calendar"] = (await connect_test_calendar(client))["id"]
    known["open"] = (await event_type(client, "open", durations=[30], min_notice_min=0))["id"]
    free = [slot["start"] for slot in await slots(anon, known["open"])][::3]
    known |= {f"t{i}": start for i, start in enumerate(free)}
    for name, start in (("b1", 1), ("b2", 2)):
        made = await book(anon, known["open"], free[start])
        assert made.status_code in {201, 202}, made.text
        known[name] = made.json()["id"]
    link = await client.post("/v1/scheduling-links", json={"event_type_id": known["open"]})
    assert link.status_code == 201, link.text
    known["link"] = link.json()["id"]
    await walk(mcp.call, known)
