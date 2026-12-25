"""Wall clock to UTC across daylight-saving changes (spec §11: Tehran, Berlin and Toronto)."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from vaght_api.domain.tz import (
    TEHRAN,
    Interval,
    intersect,
    local_day_bounds,
    local_days,
    merge,
    subtract,
    transitions,
    wall_to_utc,
    week_start,
    weekday_index,
)

BERLIN = ZoneInfo("Europe/Berlin")
TORONTO = ZoneInfo("America/Toronto")


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def minutes(intervals: list[Interval]) -> float:
    return sum(i.minutes for i in intervals)


def test_week_starts_on_saturday() -> None:
    assert weekday_index(date(2026, 10, 3)) == 0  # Saturday
    assert weekday_index(date(2026, 10, 9)) == 6  # Friday
    assert week_start(date(2026, 10, 7)) == date(2026, 10, 3)
    assert week_start(date(2026, 10, 3)) == date(2026, 10, 3)


def test_tehran_has_a_fixed_offset_since_1402() -> None:
    # 1405: no daylight-saving time, +03:30 all year
    assert wall_to_utc(date(2026, 7, 1), time(9), time(17), TEHRAN) == [
        Interval(utc(2026, 7, 1, 5, 30), utc(2026, 7, 1, 13, 30))
    ]
    assert wall_to_utc(date(2026, 12, 1), time(9), time(17), TEHRAN) == [
        Interval(utc(2026, 12, 1, 5, 30), utc(2026, 12, 1, 13, 30))
    ]
    assert transitions("Asia/Tehran", utc(2026, 1, 1), utc(2027, 1, 1)) == []


def test_tehran_history_is_honoured() -> None:
    # until Shahrivar 1401 Iran used +04:30 in summer (tzdb history)
    assert wall_to_utc(date(2021, 7, 1), time(9), time(17), TEHRAN) == [
        Interval(utc(2021, 7, 1, 4, 30), utc(2021, 7, 1, 12, 30))
    ]


def test_spring_forward_drops_the_skipped_hour() -> None:
    # Berlin 2026-03-29: 02:00 CET jumps to 03:00 CEST, so 00:00–06:00 is five hours long
    spans = wall_to_utc(date(2026, 3, 29), time(0), time(6), BERLIN)
    assert minutes(spans) == 5 * 60
    assert spans == [Interval(utc(2026, 3, 28, 23, 0), utc(2026, 3, 29, 4, 0))]
    # a rule that starts inside the gap starts when the gap ends (03:00 CEST = 01:00 UTC)
    assert wall_to_utc(date(2026, 3, 29), time(2, 30), time(4), BERLIN) == [
        Interval(utc(2026, 3, 29, 1, 0), utc(2026, 3, 29, 2, 0))
    ]


def test_fall_back_offers_the_repeated_hour_once() -> None:
    # Berlin 2026-10-25: 03:00 CEST falls back to 02:00 CET, so wall 02:00–03:00 happens twice
    spans = wall_to_utc(date(2026, 10, 25), time(0), time(6), BERLIN)
    assert minutes(spans) == 6 * 60  # six wall hours, the repeated one counted once
    assert spans[0].start == utc(2026, 10, 24, 22, 0)
    # the second pass of 02:00–03:00 (01:00–02:00 UTC) is not offered
    assert not any(
        s.overlaps(Interval(utc(2026, 10, 25, 1, 0), utc(2026, 10, 25, 2, 0))) for s in spans
    )
    assert minutes(spans) == 360


def test_toronto_changes_on_other_dates_than_berlin() -> None:
    assert minutes(wall_to_utc(date(2026, 3, 8), time(0), time(6), TORONTO)) == 5 * 60
    assert minutes(wall_to_utc(date(2026, 11, 1), time(0), time(6), TORONTO)) == 6 * 60
    # the week between the two changes: Toronto is at +4 hours of Berlin... not 6
    assert wall_to_utc(date(2026, 3, 15), time(9), time(10), TORONTO)[0].start == utc(
        2026, 3, 15, 13
    )
    assert wall_to_utc(date(2026, 3, 15), time(9), time(10), BERLIN)[0].start == utc(2026, 3, 15, 8)


def test_day_length_around_a_change() -> None:
    assert local_day_bounds(date(2026, 3, 29), BERLIN).minutes == 23 * 60
    assert local_day_bounds(date(2026, 10, 25), BERLIN).minutes == 25 * 60
    assert local_day_bounds(date(2026, 10, 25), TEHRAN).minutes == 24 * 60


def test_local_days_and_end_midnight() -> None:
    window = Interval(utc(2026, 10, 7, 20, 0), utc(2026, 10, 8, 21, 0))  # 23:30 Tehran … next day
    assert local_days(window, TEHRAN) == [date(2026, 10, 7), date(2026, 10, 8), date(2026, 10, 9)]
    assert minutes(wall_to_utc(date(2026, 10, 7), time(18), time(0), TEHRAN)) == 6 * 60


def test_interval_algebra() -> None:
    a = Interval(utc(2026, 1, 1, 9), utc(2026, 1, 1, 12))
    b = Interval(utc(2026, 1, 1, 12), utc(2026, 1, 1, 13))
    c = Interval(utc(2026, 1, 1, 10), utc(2026, 1, 1, 11))
    assert merge([b, a]) == [Interval(a.start, b.end)]
    assert subtract([a], [c]) == [
        Interval(a.start, c.start),
        Interval(c.end, a.end),
    ]
    assert intersect([a], [c, b]) == [c]
    with pytest.raises(ValueError, match="ends before"):
        Interval(a.end, a.start)


ZONES = [
    "Asia/Tehran",
    "Europe/Berlin",
    "America/Toronto",
    "Australia/Lord_Howe",
    "Asia/Kolkata",
    "UTC",
]


@settings(max_examples=120, deadline=None)
@given(
    zone=st.sampled_from(ZONES),
    day=st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 12, 31)),
    start=st.integers(min_value=0, max_value=22 * 4),
    length=st.integers(min_value=1, max_value=12 * 4),
)
def test_wall_to_utc_invariants(zone: str, day: date, start: int, length: int) -> None:
    tz = ZoneInfo(zone)
    lo = time(start // 4, start % 4 * 15)
    end_min = min(start * 15 + length * 15, 24 * 60)
    hi = time(end_min // 60 % 24, end_min % 60)
    spans = wall_to_utc(day, lo, hi, tz)
    assert spans == merge(spans)  # sorted, disjoint
    wall_lo = datetime.combine(day, lo)
    wall_hi = (
        datetime.combine(day, hi)
        if end_min < 1440
        else datetime.combine(day + timedelta(days=1), time(0))
    )
    for span in spans:
        local_start = span.start.astimezone(tz).replace(tzinfo=None)
        assert wall_lo <= local_start < wall_hi
        local_end = span.end.astimezone(tz).replace(tzinfo=None)
        assert wall_lo < local_end <= wall_hi
    # never longer than the wall-clock duration, equal when no change falls inside
    window = Interval(
        span_start := (wall_lo - timedelta(days=1)).replace(tzinfo=UTC),
        (wall_hi + timedelta(days=1)).replace(tzinfo=UTC),
    )
    assert span_start == window.start
    if not transitions(zone, window.start, window.end):
        assert minutes(spans) == (wall_hi - wall_lo).total_seconds() / 60
    else:
        assert minutes(spans) <= (wall_hi - wall_lo).total_seconds() / 60
