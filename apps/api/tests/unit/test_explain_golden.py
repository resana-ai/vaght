"""Golden scenarios for ``availability/explain`` (spec §3): the reason codes a host or a
coordinator is shown for an hour that is not offered. The codes are the contract, so every row
spells out the whole answer, including what is *not* said (no titles, no calendar content)."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time

import pytest

from vaght_api.domain import slots as s
from vaght_api.domain.tz import MIN, TEHRAN, Interval

SAT, SUN, MON, TUE, WED, THU, FRI = range(7)
WEEK = (
    *(s.WeeklyRule(d, time(9), time(17)) for d in (SAT, SUN, MON, TUE, WED)),
    s.WeeklyRule(THU, time(9), time(13)),
)
NOW = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)  # Thursday 09:30 in Tehran
RULES = s.Rules(duration_min=60, step_min=15, min_notice_min=60, window_days=30)


def at(m: int, d: int, hh: int, mm: int = 0, *, y: int = 2026) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=TEHRAN).astimezone(UTC)


def span(m: int, d: int, h1: int, h2: int) -> Interval:
    return Interval(at(m, d, h1), at(m, d, h2))


def host(host_id: str = "h1", **kw: object) -> s.HostInput:
    return s.HostInput(host_id=host_id, tz="Asia/Tehran", rules=WEEK, **kw)  # type: ignore[arg-type]


def one(h: s.HostInput | None = None, rules: s.Rules = RULES) -> Callable[[datetime], object]:
    hosts = {"h1": h or host()}
    return lambda start: s.explain(s.Team(required=("h1",)), hosts, rules, start, now=NOW)


def team(hosts: dict[str, s.HostInput], rules: s.Rules = RULES, **kw: object) -> object:
    return lambda start: s.explain(s.Team(**kw), hosts, rules, start, now=NOW)  # type: ignore[arg-type]


CAL = "cal_9"
SCENARIOS: list[tuple[str, Callable[[datetime], object], datetime, list[dict[str, str]]]] = [
    ("free hour", one(), at(10, 3, 14), []),
    ("inside the minimum notice", one(), at(10, 1, 10), [{"code": "min_notice"}]),
    ("past the booking window", one(), at(12, 1, 10), [{"code": "outside_window"}]),
    ("before the working day", one(), at(10, 3, 7), [{"code": "outside_hours"}]),
    ("ends after closing time", one(), at(10, 3, 16, 30), [{"code": "outside_hours"}]),
    ("Friday has no hours", one(), at(10, 9, 10), [{"code": "outside_hours"}]),
    ("Thursday afternoon is closed", one(), at(10, 8, 13), [{"code": "outside_hours"}]),
    (
        "an official holiday",
        one(host(closures={date(2026, 10, 4): s.DayClosure("official", "x")})),
        at(10, 4, 10),
        [{"code": "holiday"}],
    ),
    (
        "a sudden closure is a closed day too",
        one(host(closures={date(2026, 10, 4): s.DayClosure("sudden", "x")})),
        at(10, 4, 10),
        [{"code": "holiday"}],
    ),
    (
        "a tentative lunar day only labels, it does not close",
        one(host(closures={date(2026, 10, 4): s.DayClosure("lunar", "x", True, False)})),
        at(10, 4, 10),
        [],
    ),
    (
        "a reopened holiday is bookable again",
        one(
            host(
                closures={date(2026, 10, 4): s.DayClosure("official", "x")},
                overrides={date(2026, 10, 4): s.DateOverride("add", ((time(9), time(12)),))},
            )
        ),
        at(10, 4, 10),
        [],
    ),
    (
        "busy in a linked calendar names the link, not the event",
        one(host(busy=(s.Busy(span(10, 3, 11, 12), CAL),))),
        at(10, 3, 11),
        [{"code": "busy", "calendar_link_id": CAL}],
    ),
    (
        "a partial overlap is busy as well",
        one(host(busy=(s.Busy(span(10, 3, 11, 12), CAL),))),
        at(10, 3, 11, 30),
        [{"code": "busy", "calendar_link_id": CAL}],
    ),
    (
        "manual busy time is named manual",
        one(host(busy=(s.Busy(span(10, 3, 11, 12), "manual"),))),
        at(10, 3, 11),
        [{"code": "busy", "calendar_link_id": "manual"}],
    ),
    (
        "the buffer after a busy period",
        one(
            host(busy=(s.Busy(span(10, 3, 11, 12), CAL),)),
            s.Rules(60, 15, buffer_after=15, min_notice_min=60, window_days=30),
        ),
        at(10, 3, 10),
        [{"code": "buffer"}],
    ),
    (
        "the buffer before a busy period",
        one(
            host(busy=(s.Busy(span(10, 3, 11, 12), CAL),)),
            s.Rules(60, 15, buffer_before=15, min_notice_min=60, window_days=30),
        ),
        at(10, 3, 12),
        [{"code": "buffer"}],
    ),
    (
        "an existing booking is busy (no calendar to name)",
        one(host(blocks=(s.Block(span(10, 3, 11, 12), "booking", "bkg_1"),))),
        at(10, 3, 11),
        [{"code": "busy"}],
    ),
    (
        "a hold on the slot",
        one(host(blocks=(s.Block(span(10, 3, 11, 12), "hold", "hld_1"),))),
        at(10, 3, 11),
        [{"code": "hold"}],
    ),
    (
        "a temporary reservation counts as a hold",
        one(host(blocks=(s.Block(span(10, 3, 11, 12), "reservation", "rsv_1"),))),
        at(10, 3, 11),
        [{"code": "hold"}],
    ),
    (
        "the daily cap is reached",
        one(host(caps=(s.CapSpec(daily=2, day_counts={date(2026, 10, 6): 2}),))),
        at(10, 6, 10),
        [{"code": "daily_cap"}],
    ),
    (
        "the weekly cap is reached (weeks start on Saturday)",
        one(host(caps=(s.CapSpec(weekly=3, week_counts={date(2026, 10, 3): 3}),))),
        at(10, 6, 10),
        [{"code": "daily_cap"}],
    ),
    (
        "a paused host is not offered",
        one(host(paused_until=at(10, 10, 0))),
        at(10, 6, 10),
        [{"code": "outside_hours"}],
    ),
    (
        "two reasons at once, in a stable order",
        one(host(blocks=(s.Block(span(10, 1, 10, 11), "hold", "hld_1"),))),
        at(10, 1, 10),
        [{"code": "min_notice"}, {"code": "hold"}],
    ),
    (
        "in a team a busy member is named",
        team(
            {
                "a": host("a", busy=(s.Busy(span(10, 3, 10, 11), "c1"),)),
                "b": host("b"),
            },
            required=("a", "b"),
        ),
        at(10, 3, 10),
        [{"code": "member_busy", "host_id": "a", "calendar_link_id": "c1"}],
    ),
    (
        "a required member outside hours is named too",
        team({"a": host("a"), "b": host("b")}, required=("a", "b")),
        at(10, 3, 7),
        [
            {"code": "outside_hours", "host_id": "a"},
            {"code": "outside_hours", "host_id": "b"},
        ],
    ),
    (
        "a pool with a free member does not block the slot",
        team(
            {
                "a": host("a", busy=(s.Busy(span(10, 3, 10, 11), "c1"),)),
                "b": host("b"),
            },
            pools=(s.PoolSpec("pool", (s.PoolMember("a"), s.PoolMember("b"))),),
        ),
        at(10, 3, 10),
        [],
    ),
    (
        "a pool with nobody free names everyone",
        team(
            {
                "a": host("a", busy=(s.Busy(span(10, 3, 10, 11), "c1"),)),
                "b": host("b", busy=(s.Busy(span(10, 3, 10, 11), "c2"),)),
            },
            pools=(s.PoolSpec("pool", (s.PoolMember("a"), s.PoolMember("b"))),),
        ),
        at(10, 3, 10),
        [
            {"code": "member_busy", "host_id": "a", "calendar_link_id": "c1"},
            {"code": "member_busy", "host_id": "b", "calendar_link_id": "c2"},
        ],
    ),
]


def test_there_are_at_least_twenty_golden_scenarios() -> None:
    assert len(SCENARIOS) >= 20
    assert len({name for name, *_ in SCENARIOS}) == len(SCENARIOS)


@pytest.mark.parametrize(
    ("name", "ask", "start", "expected"), SCENARIOS, ids=[row[0] for row in SCENARIOS]
)
def test_explain_golden(
    name: str, ask: Callable[[datetime], object], start: datetime, expected: list[dict[str, str]]
) -> None:
    assert ask(start) == expected


def test_no_reason_carries_a_title_or_any_calendar_content() -> None:
    allowed = {"code", "host_id", "calendar_link_id"}
    for _name, ask, start, _expected in SCENARIOS:
        for entry in ask(start):  # type: ignore[attr-defined]
            assert set(entry) <= allowed


def test_the_slot_is_offered_exactly_when_explain_is_empty() -> None:
    """explain and free_slots agree on every quarter hour of a busy day."""
    h = host(
        busy=(s.Busy(span(10, 3, 11, 12), CAL),),
        blocks=(s.Block(span(10, 3, 14, 15), "hold", "hld_1"),),
        caps=(s.CapSpec(daily=5),),
    )
    team_ = s.Team(required=("h1",))
    day = Interval(at(10, 3, 0), at(10, 4, 0))
    offered = {x.start for x in s.free_slots(team_, {"h1": h}, RULES, now=NOW, query=day)}
    cursor = day.start
    while cursor < day.end:
        free = not s.explain(team_, {"h1": h}, RULES, cursor, now=NOW)
        assert free == (cursor in offered), cursor
        cursor += 15 * MIN
