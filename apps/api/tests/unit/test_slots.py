"""The slot engine: table-driven cases from the spec plus property tests across time zones."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from vaght_api.domain import slots as s
from vaght_api.domain.tz import MIN, TEHRAN, Interval, local_day_bounds

SAT, SUN, MON, TUE, WED, THU, FRI = range(7)
IRAN_WEEK = (
    *(s.WeeklyRule(d, time(9), time(17)) for d in (SAT, SUN, MON, TUE, WED)),
    s.WeeklyRule(THU, time(9), time(13)),
)
NOW = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)  # 09:30 in Tehran, Thursday


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def tehran(y: int, m: int, d: int, hh: int, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=TEHRAN).astimezone(UTC)


def host(host_id: str = "h1", tz: str = "Asia/Tehran", rules=IRAN_WEEK, **kw) -> s.HostInput:
    return s.HostInput(host_id=host_id, tz=tz, rules=tuple(rules), **kw)


def day_query(y: int, m: int, d: int, tz: ZoneInfo = TEHRAN) -> Interval:
    return local_day_bounds(date(y, m, d), tz)


def run(team: s.Team, hosts: dict[str, s.HostInput], rules: s.Rules, query: Interval, now=NOW):
    return s.free_slots(team, hosts, rules, now=now, query=query)


def single(h: s.HostInput, rules: s.Rules, query: Interval, now=NOW) -> list[s.Slot]:
    return run(s.Team(required=(h.host_id,)), {h.host_id: h}, rules, query, now)


RULES60 = s.Rules(duration_min=60, step_min=15, min_notice_min=240, window_days=60)


def local_starts(slots: list[s.Slot], tz: ZoneInfo = TEHRAN) -> list[str]:
    return [x.start.astimezone(tz).strftime("%H:%M") for x in slots]


def test_a_normal_iranian_working_day() -> None:
    slots = single(host(), RULES60, day_query(2026, 10, 3))  # a Saturday
    assert local_starts(slots)[0] == "09:00" and local_starts(slots)[-1] == "16:00"
    assert len(slots) == 29  # every 15 minutes, the last hour must end by 17:00
    assert all(x.end - x.start == timedelta(hours=1) for x in slots)


def test_thursday_is_a_half_day_and_friday_is_closed() -> None:
    thu = single(host(), RULES60, day_query(2026, 10, 8))
    assert local_starts(thu)[-1] == "12:00"
    assert single(host(), RULES60, day_query(2026, 10, 9)) == []  # Friday


def test_minimum_notice_hides_the_near_future() -> None:
    # Thursday 09:30 in Tehran, 4 hours' notice: the 12:00 slot would end at 13:00, the
    # only Thursday start left is 13:30 which is past the 13:00 close.
    assert single(host(), RULES60, day_query(2026, 10, 1)) == []
    short = s.Rules(duration_min=30, step_min=30, min_notice_min=60, window_days=60)
    assert local_starts(single(host(), short, day_query(2026, 10, 1)))[0] == "10:30"


def test_booking_window_ends_the_offers() -> None:
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0, window_days=2)
    q = Interval(NOW, NOW + timedelta(days=10))
    last = single(host(), rules, q)[-1]
    assert last.start <= NOW + timedelta(days=2)


def test_busy_period_and_buffers_block_neighbours() -> None:
    busy = s.Busy(Interval(tehran(2026, 10, 3, 11), tehran(2026, 10, 3, 12)), "cal_1")
    h = host(busy=(busy,))
    rules = s.Rules(
        duration_min=60, step_min=60, buffer_before=15, buffer_after=15, min_notice_min=0
    )
    starts = local_starts(single(h, rules, day_query(2026, 10, 3)))
    # 10:00–11:00 would end at the busy start but its 15-minute buffer touches it
    assert "10:00" not in starts and "11:00" not in starts and "12:00" not in starts
    assert starts[:2] == ["09:00", "13:00"]


def test_adjacent_bookings_add_their_buffers() -> None:
    # an existing booking 10:00–11:00 with 15 min before and after blocks 09:45–11:15
    block = s.Block(
        Interval(tehran(2026, 10, 3, 9, 45), tehran(2026, 10, 3, 11, 15)), "booking", "bkg_1"
    )
    rules = s.Rules(
        duration_min=60, step_min=15, buffer_before=15, buffer_after=15, min_notice_min=0
    )
    starts = local_starts(single(host(blocks=(block,)), rules, day_query(2026, 10, 3)))
    assert "09:00" not in starts and "11:30" in starts and "11:15" not in starts
    assert "08:45" not in starts  # outside the hours anyway


def test_holiday_closes_the_day_and_the_host_can_reopen_it() -> None:
    nowruz = {date(2026, 3, 21): s.DayClosure("official", "نوروز")}
    q = day_query(2026, 3, 21)
    now = utc(2026, 3, 1)
    assert single(host(closures=nowruz), RULES60, q, now) == []
    reopened = host(
        closures=nowruz,
        overrides={date(2026, 3, 21): s.DateOverride("add", ((time(10), time(12)),))},
    )
    assert (
        local_starts(single(reopened, RULES60, q, now))[0] == "09:00"
    )  # weekly hours + the added ones
    sat_only = host(
        closures=nowruz,
        overrides={date(2026, 3, 21): s.DateOverride("replace", ((time(10), time(12)),))},
    )
    assert local_starts(single(sat_only, RULES60, q, now)) == [
        "10:00",
        "10:15",
        "10:30",
        "10:45",
        "11:00",
    ]


def test_tentative_holiday_is_labelled_not_closed() -> None:
    possible = {date(2026, 10, 3): s.DayClosure("lunar", "احتمال تعطیلی", True, closes=False)}
    assert single(host(closures=possible), RULES60, day_query(2026, 10, 3))


def test_closed_override_with_hours_closes_only_those_hours() -> None:
    h = host(overrides={date(2026, 10, 3): s.DateOverride("closed", ((time(12), time(14)),))})
    starts = local_starts(
        single(h, s.Rules(duration_min=60, step_min=60, min_notice_min=0), day_query(2026, 10, 3))
    )
    assert starts == ["09:00", "10:00", "11:00", "14:00", "15:00", "16:00"]
    closed = host(overrides={date(2026, 10, 3): s.DateOverride("closed")})
    assert single(closed, RULES60, day_query(2026, 10, 3)) == []


def test_daily_and_weekly_caps_count_existing_bookings() -> None:
    day = date(2026, 10, 3)
    capped = host(caps=(s.CapSpec(daily=2, day_counts={day: 2}),))
    assert single(capped, RULES60, day_query(2026, 10, 3)) == []
    assert single(capped, RULES60, day_query(2026, 10, 4))  # the next day is open
    weekly = host(caps=(s.CapSpec(weekly=3, week_counts={date(2026, 10, 3): 3}),))
    assert single(weekly, RULES60, day_query(2026, 10, 7)) == []  # Wednesday of the same week
    assert single(weekly, RULES60, day_query(2026, 10, 10))  # Saturday starts a new week


def test_paused_member_has_no_slots_until_the_end_of_the_pause() -> None:
    h = host(paused_until=tehran(2026, 10, 4, 0))
    assert single(h, RULES60, day_query(2026, 10, 3)) == []
    assert single(h, RULES60, day_query(2026, 10, 4))


# ---- daylight saving -------------------------------------------------------------------------

BERLIN_RULES = tuple(s.WeeklyRule(d, time(9), time(17)) for d in range(7))


def test_berlin_hours_shift_in_utc_around_the_change() -> None:
    h = host("b", "Europe/Berlin", BERLIN_RULES)
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    now = utc(2026, 3, 1)
    before = single(h, rules, Interval(utc(2026, 3, 28), utc(2026, 3, 29)), now)  # CET, +1
    after = single(h, rules, Interval(utc(2026, 3, 29), utc(2026, 3, 30)), now)  # CEST, +2
    assert before[0].start == utc(2026, 3, 28, 8) and after[0].start == utc(2026, 3, 29, 7)


def test_the_hour_that_does_not_exist_is_never_offered() -> None:
    night = tuple(s.WeeklyRule(d, time(0), time(6)) for d in range(7))
    h = host("b", "Europe/Berlin", night)
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    berlin = ZoneInfo("Europe/Berlin")
    starts = local_starts(single(h, rules, day_query(2026, 3, 29, berlin), utc(2026, 3, 1)), berlin)
    assert starts == ["00:00", "01:00", "03:00", "04:00", "05:00"]  # no 02:00


def test_the_repeated_hour_is_offered_once() -> None:
    night = tuple(s.WeeklyRule(d, time(0), time(6)) for d in range(7))
    h = host("b", "Europe/Berlin", night)
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    berlin = ZoneInfo("Europe/Berlin")
    starts = local_starts(
        single(h, rules, day_query(2026, 10, 25, berlin), utc(2026, 10, 1)), berlin
    )
    assert starts == ["00:00", "01:00", "02:00", "03:00", "04:00", "05:00"]


# ---- teams --------------------------------------------------------------------------------------


def panel_hosts() -> dict[str, s.HostInput]:
    tehran_cto = host("cto", "Asia/Tehran", IRAN_WEEK)
    berlin_eng = host("eng", "Europe/Berlin", BERLIN_RULES)
    return {"cto": tehran_cto, "eng": berlin_eng}


def test_a_panel_across_two_zones_returns_only_times_everybody_is_free() -> None:
    hosts = panel_hosts()
    rules = s.Rules(duration_min=45, step_min=15, min_notice_min=0)
    team = s.Team(required=("cto", "eng"))
    q = day_query(2026, 10, 3)
    slots = run(team, hosts, rules, q, now=utc(2026, 9, 1))
    assert slots
    cto = {x.start for x in single(hosts["cto"], rules, q, utc(2026, 9, 1))}
    eng = {
        x.start
        for x in single(
            hosts["eng"],
            rules,
            Interval(q.start - timedelta(days=1), q.end + timedelta(days=1)),
            utc(2026, 9, 1),
        )
    }
    assert {x.start for x in slots} <= cto & eng
    # Tehran 09:00–17:00 = 05:30Z–13:30Z; Berlin 09:00–17:00 CEST = 07:00Z–15:00Z → 07:00Z–13:30Z
    assert min(x.start for x in slots) == utc(2026, 10, 3, 7, 0)
    assert max(x.end for x in slots) <= utc(2026, 10, 3, 13, 30)


def test_one_busy_required_member_removes_the_slot_for_the_panel() -> None:
    hosts = panel_hosts()
    hosts["eng"] = host(
        "eng",
        "Europe/Berlin",
        BERLIN_RULES,
        busy=(s.Busy(Interval(utc(2026, 10, 3, 8), utc(2026, 10, 3, 9)), "c"),),
    )
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    slots = run(
        s.Team(required=("cto", "eng")), hosts, rules, day_query(2026, 10, 3), utc(2026, 9, 1)
    )
    assert utc(2026, 10, 3, 8) not in {x.start for x in slots}
    assert utc(2026, 10, 3, 7) in {x.start for x in slots}


def pool_of(*ids: str, strategy: s.Strategy = "balanced", **loads) -> s.PoolSpec:
    return s.PoolSpec(
        "pool_1",
        tuple(s.PoolMember(i, **loads.get(i, {})) for i in ids),
        strategy=strategy,
    )


def test_round_robin_offers_a_slot_when_any_member_is_free() -> None:
    hosts = {
        "a": host(
            "a", busy=(s.Busy(Interval(tehran(2026, 10, 3, 9), tehran(2026, 10, 3, 17)), "x"),)
        ),
        "b": host("b"),
    }
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    slots = run(
        s.Team(pools=(pool_of("a", "b"),)), hosts, rules, day_query(2026, 10, 3), utc(2026, 9, 1)
    )
    assert slots and all(x.hosts == ("b",) for x in slots)


def test_round_robin_assignment_balances_load_then_oldest_then_id() -> None:
    hosts = {i: host(i) for i in "abc"}
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    start = tehran(2026, 10, 3, 10)
    old, new = utc(2026, 9, 1), utc(2026, 9, 20)
    cases = [
        # (members' load, last assigned) -> chosen
        ({"a": {"load": 3}, "b": {"load": 1}, "c": {"load": 2}}, "b"),
        (
            {"a": {"load": 2, "weight": 4}, "b": {"load": 1}, "c": {"load": 1}},
            "a",
        ),  # 0.5 per weight
        (
            {
                "a": {"load": 1, "last_assigned_at": new},
                "b": {"load": 1, "last_assigned_at": old},
                "c": {"load": 1, "last_assigned_at": new},
            },
            "b",
        ),
        ({}, "a"),  # a full tie breaks on the host id
    ]
    for loads, expected in cases:
        team = s.Team(pools=(pool_of("a", "b", "c", **loads),))
        assert s.assign(team, hosts, rules, start, now=utc(2026, 9, 1)) == (expected,)


def test_priority_strategy_prefers_the_higher_priority_then_load() -> None:
    hosts = {i: host(i) for i in "ab"}
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    pool = s.PoolSpec(
        "p",
        (s.PoolMember("a", priority=2), s.PoolMember("b", priority=5, load=9)),
        strategy="priority",
    )
    chosen = s.assign(
        s.Team(pools=(pool,)), hosts, rules, tehran(2026, 10, 3, 10), now=utc(2026, 9, 1)
    )
    assert chosen == ("b",)


def test_max_availability_keeps_the_most_constrained_member_for_last() -> None:
    # "a" has hours on this day only, "b" has plenty: the slot goes to the member with fewer free slots
    hosts = {"a": host("a", rules=[s.WeeklyRule(SAT, time(10), time(12))]), "b": host("b")}
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    team = s.Team(pools=(pool_of("a", "b", strategy="max_availability"),))
    slot = next(
        x
        for x in run(team, hosts, rules, day_query(2026, 10, 3), utc(2026, 9, 1))
        if x.start == tehran(2026, 10, 3, 10)
    )
    assert slot.hosts == ("a",)


def test_panel_with_a_pool_member_needs_the_required_and_one_of_the_pool() -> None:
    hosts = {
        "cto": host("cto"),
        "x": host("x"),
        "y": host(
            "y", busy=(s.Busy(Interval(tehran(2026, 10, 3, 9), tehran(2026, 10, 3, 17)), "c"),)
        ),
    }
    team = s.Team(required=("cto",), pools=(pool_of("x", "y"),))
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    slots = run(team, hosts, rules, day_query(2026, 10, 3), utc(2026, 9, 1))
    assert slots and all(set(x.hosts) == {"cto", "x"} for x in slots)


def test_a_slot_that_is_nobody_s_free_time_cannot_be_assigned() -> None:
    hosts = {"a": host("a")}
    team = s.Team(pools=(pool_of("a"),))
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    assert (
        s.assign(team, hosts, rules, tehran(2026, 10, 9, 10), now=utc(2026, 9, 1)) is None
    )  # Friday
    assert (
        s.assign(team, hosts, rules, tehran(2026, 10, 3, 10), now=utc(2026, 9, 1), exclude=("a",))
        is None
    )


def test_core_hours_score_prefers_reasonable_times() -> None:
    hosts = panel_hosts()
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    slots = run(
        s.Team(required=("cto", "eng")), hosts, rules, day_query(2026, 10, 3), utc(2026, 9, 1)
    )
    by_start = {x.start: x.score for x in slots}
    assert by_start[utc(2026, 10, 3, 7, 0)] < max(by_start.values())  # 10:30 Tehran / 09:00 Berlin


# ---- explain ------------------------------------------------------------------------------------


def codes(items: list[dict[str, str]]) -> list[str]:
    return [i["code"] for i in items]


def test_explain_gives_the_reason_code_not_the_calendar_content() -> None:
    busy = s.Busy(Interval(tehran(2026, 10, 3, 11), tehran(2026, 10, 3, 12)), "cal_9")
    h = host(
        busy=(busy,),
        closures={date(2026, 10, 4): s.DayClosure("official", "x")},
        caps=(s.CapSpec(daily=1, day_counts={date(2026, 10, 6): 1}),),
    )
    team = s.Team(required=("h1",))
    rules = s.Rules(duration_min=60, step_min=15, min_notice_min=60, window_days=30)
    ex = lambda start: s.explain(team, {"h1": h}, rules, start, now=NOW)  # noqa: E731
    assert ex(tehran(2026, 10, 3, 11)) == [{"code": "busy", "calendar_link_id": "cal_9"}]
    assert "buffer" not in codes(
        ex(tehran(2026, 10, 3, 10))
    )  # ends exactly when the busy period starts
    assert codes(ex(tehran(2026, 10, 4, 10))) == ["holiday"]
    assert codes(ex(tehran(2026, 10, 3, 7))) == ["outside_hours"]
    assert codes(ex(tehran(2026, 10, 6, 10))) == ["daily_cap"]
    assert codes(ex(tehran(2026, 10, 1, 10))) == ["min_notice"] or "min_notice" in codes(
        ex(tehran(2026, 10, 1, 10))
    )
    assert "outside_window" in codes(ex(tehran(2027, 3, 1, 10)))
    assert ex(tehran(2026, 10, 3, 14)) == []


def test_explain_says_buffer_when_only_the_buffer_collides() -> None:
    busy = s.Busy(Interval(tehran(2026, 10, 3, 11), tehran(2026, 10, 3, 12)), "cal_9")
    rules = s.Rules(duration_min=60, step_min=15, buffer_after=15, min_notice_min=0)
    out = s.explain(
        s.Team(required=("h1",)),
        {"h1": host(busy=(busy,))},
        rules,
        tehran(2026, 10, 3, 10),
        now=NOW,
    )
    assert codes(out) == ["buffer"]


def test_explain_names_the_member_in_a_team() -> None:
    hosts = {
        "a": host(
            "a", busy=(s.Busy(Interval(tehran(2026, 10, 3, 10), tehran(2026, 10, 3, 11)), "c1"),)
        ),
        "b": host("b"),
    }
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    out = s.explain(s.Team(required=("a", "b")), hosts, rules, tehran(2026, 10, 3, 10), now=NOW)
    assert out == [{"code": "member_busy", "host_id": "a", "calendar_link_id": "c1"}]


# ---- properties ---------------------------------------------------------------------------------

ZONE_CHOICES = [
    "Asia/Tehran",
    "Europe/Berlin",
    "America/Toronto",
    "Asia/Kolkata",
    "Australia/Lord_Howe",
]


@st.composite
def hosts_with_busy(draw: st.DrawFn) -> tuple[s.HostInput, datetime]:
    tz = draw(st.sampled_from(ZONE_CHOICES))
    start_h = draw(st.integers(0, 12))
    length = draw(st.integers(2, 11))
    rules = tuple(s.WeeklyRule(d, time(start_h), time(min(start_h + length, 23))) for d in range(7))
    base = draw(
        st.datetimes(min_value=datetime(2026, 1, 1), max_value=datetime(2027, 12, 31))
    ).replace(tzinfo=UTC)
    busy = []
    for _ in range(draw(st.integers(0, 4))):
        lo = base + timedelta(
            hours=draw(st.integers(0, 24 * 5)), minutes=draw(st.sampled_from([0, 15, 30, 45]))
        )
        busy.append(s.Busy(Interval(lo, lo + timedelta(minutes=draw(st.integers(15, 240)))), "c"))
    return s.HostInput("h", tz, rules, busy=tuple(busy)), base


@settings(max_examples=60, deadline=None)
@given(
    data=hosts_with_busy(),
    duration=st.sampled_from([15, 30, 45, 60, 90]),
    before=st.sampled_from([0, 10, 15]),
    after=st.sampled_from([0, 5, 15]),
)
def test_slots_respect_hours_busy_and_buffers_in_every_zone(data, duration, before, after) -> None:
    h, base = data
    rules = s.Rules(
        duration_min=duration,
        step_min=15,
        buffer_before=before,
        buffer_after=after,
        min_notice_min=0,
        window_days=400,
    )
    query = Interval(base, base + timedelta(days=5))
    slots = single(h, rules, query, now=base - timedelta(days=1))
    tz = ZoneInfo(h.tz)
    assert slots == sorted(slots, key=lambda x: x.start)
    assert len({x.start for x in slots}) == len(slots)
    for slot in slots:
        assert query.start <= slot.start < query.end
        local = slot.start.astimezone(tz), slot.end.astimezone(tz)
        assert local[0].date() == local[1].date() or local[1].time() == time(
            0
        )  # inside one day's hours
        assert h.rules[0].start <= local[0].time()
        padded = Interval(slot.start - before * MIN, slot.end + after * MIN)
        assert not any(b.interval.overlaps(padded) for b in h.busy)
    # determinism: same input, same output
    assert slots == single(h, rules, query, now=base - timedelta(days=1))


@settings(max_examples=40, deadline=None)
@given(data=hosts_with_busy(), extra=st.integers(0, 36))
def test_more_busy_time_never_adds_slots(data, extra) -> None:
    h, base = data
    rules = s.Rules(duration_min=30, step_min=15, min_notice_min=0, window_days=400)
    query = Interval(base, base + timedelta(days=4))
    before = {x.start for x in single(h, rules, query, now=base - timedelta(days=1))}
    lo = base + timedelta(hours=extra)
    busier = s.HostInput(
        h.host_id, h.tz, h.rules, busy=(*h.busy, s.Busy(Interval(lo, lo + timedelta(hours=2)), "c"))
    )
    after = {x.start for x in single(busier, rules, query, now=base - timedelta(days=1))}
    assert after <= before


@settings(max_examples=30, deadline=None)
@given(a=hosts_with_busy(), b=hosts_with_busy())
def test_a_panel_is_the_intersection_of_its_members(a, b) -> None:
    ha, base = a
    hb = s.HostInput("h2", b[0].tz, b[0].rules, busy=b[0].busy)
    rules = s.Rules(duration_min=30, step_min=15, min_notice_min=0, window_days=400)
    query = Interval(base, base + timedelta(days=3))
    now = base - timedelta(days=1)
    panel = {
        x.start for x in run(s.Team(required=("h", "h2")), {"h": ha, "h2": hb}, rules, query, now)
    }
    alone_a = {
        x.start
        for x in single(ha, rules, Interval(query.start, query.end + timedelta(days=1)), now)
    }
    alone_b = {
        x.start
        for x in single(hb, rules, Interval(query.start, query.end + timedelta(days=1)), now)
    }
    assert panel <= alone_a and panel <= alone_b


@pytest.mark.parametrize("seed", range(3))
def test_round_robin_assignment_is_deterministic(seed: int) -> None:
    hosts = {i: host(i) for i in "abcd"}
    pool = pool_of(*"abcd", a={"load": seed}, b={"load": 3 - seed})
    team = s.Team(pools=(pool,))
    rules = s.Rules(duration_min=60, step_min=60, min_notice_min=0)
    first = s.assign(team, hosts, rules, tehran(2026, 10, 3, 10), now=utc(2026, 9, 1))
    assert all(
        s.assign(team, hosts, rules, tehran(2026, 10, 3, 10), now=utc(2026, 9, 1)) == first
        for _ in range(5)
    )
