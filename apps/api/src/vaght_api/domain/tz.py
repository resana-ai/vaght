"""Wall-clock time in IANA zones, exactly (spec §3 "موتور دسترس‌پذیری": time zones and DST).

Everything is stored and compared in UTC; hosts and members define their hours as wall-clock
rules in their own zone. Converting "09:00–17:00 on 2026-03-29 in Europe/Berlin" to UTC is the
place where daylight-saving time bites, so it lives here, is pure, and is property-tested:

- a wall time that does not exist (spring forward) is dropped: nobody can be available in the
  skipped hour, and a rule that starts inside the gap starts when the gap ends;
- a wall time that happens twice (fall back) is offered once, on its first pass;
- ``Asia/Tehran`` has no daylight-saving time since 1402 (last change in Shahrivar 1401), but
  the tzdb history is honoured for old data.

Weeks start on Saturday: ``weekday_index`` is 0 for Saturday and 6 for Friday.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vaght_api.errors import Problem

TEHRAN = ZoneInfo("Asia/Tehran")
MIN = timedelta(minutes=1)
DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True, order=True)
class Interval:
    """A half-open interval ``[start, end)`` of aware datetimes (UTC by convention)."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("interval ends before it starts")

    @property
    def minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60

    def overlaps(self, other: Interval) -> bool:
        return self.start < other.end and other.start < self.end

    def contains(self, other: Interval) -> bool:
        return self.start <= other.start and other.end <= self.end


def zone(name: str) -> ZoneInfo:
    """A zone by IANA name, or a 422 problem (never a 500) for an unknown one."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise Problem(422, "validation-error", "Unknown time zone", detail=name[:60]) from exc


def is_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError, OSError:
        return False
    return True


def weekday_index(day: date) -> int:
    """0 = Saturday … 6 = Friday (the Iranian week)."""
    return (day.weekday() + 2) % 7


def week_start(day: date) -> date:
    """The Saturday that starts the week containing ``day``."""
    return day - timedelta(days=weekday_index(day))


def utc(value: datetime) -> datetime:
    """Normalise to UTC; naive values are refused so a missing zone never passes silently."""
    if value.tzinfo is None:
        raise ValueError("naive datetime")
    return value.astimezone(UTC)


# --- transitions -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Transition:
    at: datetime  # the UTC instant the offset changes
    before: timedelta
    after: timedelta

    @property
    def is_gap(self) -> bool:
        return self.after > self.before

    @property
    def is_fold(self) -> bool:
        return self.after < self.before


def _offset(tz: tzinfo, at: datetime) -> timedelta:
    return at.astimezone(tz).utcoffset() or timedelta(0)


@lru_cache(maxsize=1024)
def _year_transitions(name: str, year: int) -> tuple[Transition, ...]:
    tz = ZoneInfo(name)
    found: list[Transition] = []
    day = datetime(year, 1, 1, tzinfo=UTC) - DAY
    end = datetime(year + 1, 1, 1, tzinfo=UTC) + DAY
    previous = _offset(tz, day)
    while day < end:
        following = day + DAY
        offset = _offset(tz, following)
        if offset != previous:
            lo, hi = day, following  # offset(lo) == previous, offset(hi) == offset
            while hi - lo > timedelta(seconds=1):
                mid = lo + (hi - lo) / 2
                if _offset(tz, mid) == previous:
                    lo = mid
                else:
                    hi = mid
            at = hi.replace(microsecond=0)
            if year <= at.year <= year:
                found.append(Transition(at, previous, offset))
            previous = offset
        day = following
    return tuple(found)


def transitions(name: str, start: datetime, end: datetime) -> list[Transition]:
    """Offset changes of the zone with ``start <= at < end`` (UTC instants), in order."""
    out: list[Transition] = []
    for year in range(start.astimezone(UTC).year, end.astimezone(UTC).year + 1):
        out.extend(t for t in _year_transitions(name, year) if start <= t.at < end)
    return out


# --- wall clock → UTC -------------------------------------------------------------------------


def _naive(day: date, at: time) -> datetime:
    return datetime.combine(day, at)


def wall_to_utc(day: date, start: time, end: time, tz: ZoneInfo) -> list[Interval]:
    """The UTC intervals during which the wall clock of ``tz`` reads ``[start, end)`` on ``day``.

    ``end`` may be ``time(0, 0)`` meaning midnight at the end of the day. Skipped wall times are
    absent; repeated wall times appear once (their first pass).
    """
    ws = _naive(day, start)
    we = _naive(day + DAY, time(0)) if end == time(0) and start != end else _naive(day, end)
    if we <= ws:
        return []
    name = tz.key
    probe_lo = (ws - timedelta(days=1)).replace(tzinfo=UTC)
    probe_hi = (we + timedelta(days=1)).replace(tzinfo=UTC)
    changes = transitions(name, probe_lo, probe_hi)
    # segments of constant offset on the UTC line: (from, to, offset, first_valid_wall)
    first_offset = _offset(tz, probe_lo)
    segments: list[tuple[datetime, datetime, timedelta, datetime | None]] = []
    cursor, offset = probe_lo, first_offset
    valid_from: datetime | None = None  # wall time from which the segment counts (after a fold)
    for change in changes:
        segments.append((cursor, change.at, offset, valid_from))
        valid_from = (change.at + change.before).replace(tzinfo=None) if change.is_fold else None
        cursor, offset = change.at, change.after
    segments.append((cursor, probe_hi, offset, valid_from))
    out: list[Interval] = []
    for seg_start, seg_end, seg_offset, valid in segments:
        wall_lo = (seg_start + seg_offset).replace(tzinfo=None)
        wall_hi = (seg_end + seg_offset).replace(tzinfo=None)
        lo = max(ws, wall_lo, valid) if valid is not None else max(ws, wall_lo)
        hi = min(we, wall_hi)
        if lo < hi:
            out.append(
                Interval(
                    (lo - seg_offset).replace(tzinfo=UTC), (hi - seg_offset).replace(tzinfo=UTC)
                )
            )
    return merge(out)


def local_day_bounds(day: date, tz: ZoneInfo) -> Interval:
    """The UTC span of a calendar day in ``tz`` (23, 24 or 25 hours long around a change)."""
    start = wall_to_utc(day, time(0), time(0), tz)
    if not start:  # a zone whose midnight does not exist: the day starts when the gap ends
        probe = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
        nxt = datetime.combine(day + DAY, time(0), tzinfo=tz).astimezone(UTC)
        return Interval(probe, nxt)
    return Interval(start[0].start, start[-1].end)


def local_days(window: Interval, tz: ZoneInfo) -> list[date]:
    """Every local date of ``tz`` that intersects ``window``."""
    first = window.start.astimezone(tz).date()
    last = (
        (window.end - timedelta(microseconds=1)).astimezone(tz).date()
        if window.end > window.start
        else first
    )
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


# --- interval algebra -------------------------------------------------------------------------


def merge(intervals: Iterable[Interval]) -> list[Interval]:
    """Sorted, non-overlapping, touching intervals joined."""
    ordered = sorted(intervals)
    out: list[Interval] = []
    for item in ordered:
        if item.end <= item.start:
            continue
        if out and item.start <= out[-1].end:
            if item.end > out[-1].end:
                out[-1] = Interval(out[-1].start, item.end)
        else:
            out.append(item)
    return out


def subtract(base: Sequence[Interval], holes: Iterable[Interval]) -> list[Interval]:
    """``base`` (merged) minus ``holes``."""
    cuts = merge(holes)
    out: list[Interval] = []
    for item in base:
        pieces = [item]
        for cut in cuts:
            if cut.end <= item.start or cut.start >= item.end:
                continue
            nxt: list[Interval] = []
            for piece in pieces:
                if cut.end <= piece.start or cut.start >= piece.end:
                    nxt.append(piece)
                    continue
                if piece.start < cut.start:
                    nxt.append(Interval(piece.start, cut.start))
                if cut.end < piece.end:
                    nxt.append(Interval(cut.end, piece.end))
            pieces = nxt
        out.extend(pieces)
    return out


def intersect(a: Sequence[Interval], b: Sequence[Interval]) -> list[Interval]:
    """Intersection of two merged interval lists (two-pointer sweep)."""
    out: list[Interval] = []
    i = j = 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i].start, b[j].start), min(a[i].end, b[j].end)
        if lo < hi:
            out.append(Interval(lo, hi))
        if a[i].end < b[j].end:
            i += 1
        else:
            j += 1
    return out


def clip(intervals: Iterable[Interval], window: Interval) -> list[Interval]:
    return intersect(merge(intervals), [window]) if window.end > window.start else []
