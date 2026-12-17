"""The availability engine (spec §3 "موتور دسترس‌پذیری"): a pure, deterministic function.

    free = (weekly hours ∪ additive overrides) − closed overrides − holidays − calendar busy
           − bookings, holds and temporary reservations (all with their buffers),
    limited to [now + minimum notice, now + booking window], then caps and the start grid.

Same input, same output, stable ordering, no randomness and no AI on the path. A team is a set of
*required* hosts (every one must be free: a panel) and *pools* (at least ``min`` of the members
must be free: round robin is one pool with ``min = 1``); one single host is one required host.

``explain`` runs the very same predicates and returns the reason codes of the spec instead of a
yes/no (``min_notice``, ``outside_window``, ``outside_hours``, ``holiday``, ``buffer``, ``busy``,
``hold``, ``daily_cap``, ``member_busy``). Guests never see reasons.
"""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from vaght_api.domain.tz import (
    DAY,
    MIN,
    Interval,
    clip,
    intersect,
    local_days,
    merge,
    wall_to_utc,
    week_start,
    weekday_index,
    zone,
)

type OverrideKind = Literal["closed", "add", "replace"]
type ClosureKind = Literal["official", "lunar", "sudden", "org"]
type Strategy = Literal["balanced", "max_availability", "priority"]
type Reason = Literal[
    "min_notice",
    "outside_window",
    "outside_hours",
    "holiday",
    "buffer",
    "busy",
    "hold",
    "daily_cap",
    "member_busy",
]

DEFAULT_CORE_HOURS = (time(10, 0), time(16, 0))
MAX_SLOTS = 20_000


@dataclass(frozen=True, slots=True)
class WeeklyRule:
    weekday: int  # 0 = Saturday … 6 = Friday
    start: time
    end: time


@dataclass(frozen=True, slots=True)
class DateOverride:
    """One date of a schedule. ``closed`` without intervals closes the whole day, with intervals
    only those hours; ``add`` joins the weekly hours; ``replace`` is the only hours of the day."""

    kind: OverrideKind
    intervals: tuple[tuple[time, time], ...] = ()


@dataclass(frozen=True, slots=True)
class DayClosure:
    """A day closed (or only labelled) by a holiday or a closure. A "possible holiday" of a lunar
    event that is not yet announced has ``closes=False``: it is shown, not closed."""

    kind: ClosureKind
    title: str = ""
    tentative: bool = False
    closes: bool = True


@dataclass(frozen=True, slots=True)
class Busy:
    """A busy period of one calendar: start and end only, never a title (spec §10)."""

    interval: Interval
    source: str  # calendar link id, or "manual"


@dataclass(frozen=True, slots=True)
class Block:
    """A period an internal booking, hold or temporary reservation takes, buffers included."""

    interval: Interval
    kind: Literal["booking", "hold", "reservation"]
    ref: str


@dataclass(frozen=True, slots=True)
class CapSpec:
    """A daily and/or weekly limit with what is already counted (``pending_*`` bookings too).

    Days are the host's local days, weeks start on Saturday and are keyed by that Saturday."""

    daily: int | None = None
    weekly: int | None = None
    day_counts: Mapping[date, int] = field(default_factory=dict)
    week_counts: Mapping[date, int] = field(default_factory=dict)

    def reached(self, day: date) -> bool:
        if self.daily is not None and self.day_counts.get(day, 0) >= self.daily:
            return True
        return self.weekly is not None and self.week_counts.get(week_start(day), 0) >= self.weekly


@dataclass(frozen=True, slots=True)
class Period:
    """A dated working-hours plan ("Ramadan", "summer"): inside its range it replaces the base."""

    start: date
    end: date
    rules: tuple[WeeklyRule, ...]


@dataclass(frozen=True, slots=True)
class HostInput:
    host_id: str
    tz: str
    rules: tuple[WeeklyRule, ...]
    periods: tuple[Period, ...] = ()
    overrides: Mapping[date, DateOverride] = field(default_factory=dict)
    closures: Mapping[date, DayClosure] = field(default_factory=dict)
    busy: tuple[Busy, ...] = ()
    blocks: tuple[Block, ...] = ()
    caps: tuple[CapSpec, ...] = ()
    core_hours: tuple[time, time] = DEFAULT_CORE_HOURS
    paused_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class PoolMember:
    host_id: str
    weight: int = 1
    priority: int = 3  # 1..5, higher is chosen first by the "priority" strategy
    load: int = 0  # bookings in the fairness window
    last_assigned_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PoolSpec:
    pool_id: str
    members: tuple[PoolMember, ...]
    min: int = 1
    strategy: Strategy = "balanced"


@dataclass(frozen=True, slots=True)
class Rules:
    duration_min: int
    step_min: int = 15
    buffer_before: int = 0
    buffer_after: int = 0
    min_notice_min: int = 240
    window_days: int = 60

    def __post_init__(self) -> None:
        if self.duration_min < 1 or self.step_min < 1:
            raise ValueError("duration and step must be positive")


@dataclass(frozen=True, slots=True)
class Team:
    required: tuple[str, ...] = ()
    pools: tuple[PoolSpec, ...] = ()

    @property
    def host_ids(self) -> tuple[str, ...]:
        ids = list(self.required)
        for pool in self.pools:
            ids.extend(m.host_id for m in pool.members if m.host_id not in ids)
        return tuple(dict.fromkeys(ids))


@dataclass(frozen=True, slots=True)
class Slot:
    start: datetime
    end: datetime
    hosts: tuple[str, ...]  # everyone who attends: required hosts and the chosen pool members
    score: int = 0  # members inside their core hours (panels prefer higher)


# --- one host's view --------------------------------------------------------------------------


def day_hours(host: HostInput, day: date) -> list[tuple[time, time]]:
    """The wall-clock hours of one local day: weekly rules, then the host's date override and
    then holidays (an ``add`` or ``replace`` override of the host reopens a holiday)."""
    override = host.overrides.get(day)
    closure = host.closures.get(day)
    plan = next((p.rules for p in host.periods if p.start <= day <= p.end), host.rules)
    weekly = sorted((r.start, r.end) for r in plan if r.weekday == weekday_index(day))
    if override is not None and override.kind in {"add", "replace"}:
        return (
            sorted(override.intervals)
            if override.kind == "replace"
            else sorted([*weekly, *override.intervals])
        )
    if closure is not None and closure.closes:
        return []
    if override is not None and override.kind == "closed":
        if not override.intervals:
            return []
        return _minus_wall(weekly, override.intervals)
    return weekly


def _minus_wall(
    base: Sequence[tuple[time, time]], holes: Sequence[tuple[time, time]]
) -> list[tuple[time, time]]:
    def minutes(t: time) -> int:
        return t.hour * 60 + t.minute

    out: list[tuple[int, int]] = []
    for lo, hi in ((minutes(a), minutes(b) or 1440) for a, b in base):
        pieces = [(lo, hi)]
        for hlo, hhi in ((minutes(a), minutes(b) or 1440) for a, b in holes):
            nxt: list[tuple[int, int]] = []
            for plo, phi in pieces:
                if hhi <= plo or hlo >= phi:
                    nxt.append((plo, phi))
                    continue
                if plo < hlo:
                    nxt.append((plo, hlo))
                if hhi < phi:
                    nxt.append((hhi, phi))
            pieces = nxt
        out.extend(pieces)
    return [(time(a // 60, a % 60), time(b // 60 % 24, b % 60)) for a, b in out if b > a]


def working_intervals(host: HostInput, window: Interval) -> list[Interval]:
    """Working hours of the host as merged UTC intervals inside ``window``."""
    tz = zone(host.tz)
    spans: list[Interval] = []
    for day in local_days(Interval(window.start - DAY, window.end + DAY), tz):
        for lo, hi in day_hours(host, day):
            spans.extend(wall_to_utc(day, lo, hi, tz))
    return clip(spans, window)


class _Index:
    """Merged intervals with an O(log n) overlap test."""

    def __init__(self, intervals: Sequence[Interval]) -> None:
        self.items = merge(intervals)
        self._starts = [i.start for i in self.items]

    def overlaps(self, probe: Interval) -> bool:
        k = bisect_left(self._starts, probe.end) - 1
        return k >= 0 and self.items[k].end > probe.start

    def covers(self, probe: Interval) -> bool:
        k = bisect_left(self._starts, probe.start + timedelta(microseconds=1)) - 1
        return k >= 0 and self.items[k].contains(probe)


class _HostView:
    def __init__(self, host: HostInput, window: Interval, rules: Rules) -> None:
        self.host = host
        self.tz = zone(host.tz)
        self.working = _Index(working_intervals(host, window))
        self.busy = _Index([b.interval for b in host.busy])
        self.holds = _Index([b.interval for b in host.blocks if b.kind != "booking"])
        self.booked = _Index([b.interval for b in host.blocks if b.kind == "booking"])
        self.rules = rules

    def blocked(self, start: datetime, end: datetime) -> Interval:
        return Interval(start - self.rules.buffer_before * MIN, end + self.rules.buffer_after * MIN)

    def free(self, start: datetime, end: datetime) -> bool:
        if self.host.paused_until is not None and start < self.host.paused_until:
            return False
        probe = self.blocked(start, end)
        if not self.working.covers(Interval(start, end)):
            return False
        if self.busy.overlaps(probe) or self.holds.overlaps(probe) or self.booked.overlaps(probe):
            return False
        day = start.astimezone(self.tz).date()
        return not any(cap.reached(day) for cap in self.host.caps)

    def reasons(self, start: datetime, end: datetime) -> list[Reason]:
        out: list[Reason] = []
        day = start.astimezone(self.tz).date()
        host = self.host
        closure = host.closures.get(day)
        override = host.overrides.get(day)
        reopened = override is not None and override.kind in {"add", "replace"}
        if closure is not None and closure.closes and not reopened:
            out.append("holiday")
        elif not self.working.covers(Interval(start, end)):
            out.append("outside_hours")
        if host.paused_until is not None and start < host.paused_until:
            out.append("outside_hours")
        probe = self.blocked(start, end)
        core = Interval(start, end)
        if self.busy.overlaps(core):
            out.append("busy")
        elif self.busy.overlaps(probe):
            out.append("buffer")
        if self.holds.overlaps(core) or self.booked.overlaps(core):
            out.append("hold" if self.holds.overlaps(core) else "busy")
        elif (self.holds.overlaps(probe) or self.booked.overlaps(probe)) and "buffer" not in out:
            out.append("buffer")
        if any(cap.reached(day) for cap in host.caps):
            out.append("daily_cap")
        return list(dict.fromkeys(out))


# --- candidates and assignment ----------------------------------------------------------------


def bookable_window(now: datetime, rules: Rules, query: Interval) -> Interval:
    """``[now + minimum notice, now + booking window]`` clipped to the query."""
    lo = max(query.start, now + rules.min_notice_min * MIN)
    hi = min(query.end, now + timedelta(days=rules.window_days))
    return Interval(lo, hi) if hi > lo else Interval(lo, lo)


def grid(
    spans: Sequence[Interval], rules: Rules, window: Interval
) -> list[tuple[datetime, datetime]]:
    """Slot starts every ``step`` minutes from the start of each working span (so a busy period
    never shifts the grid), with ``window.start <= start < window.end``."""
    duration, step = rules.duration_min * MIN, rules.step_min * MIN
    out: list[tuple[datetime, datetime]] = []
    for span in spans:
        start = span.start
        if window.start > start:
            start += (
                -((start - window.start) // step) * step
            )  # the first grid point >= window.start
        while start < window.end and start + duration <= span.end:
            out.append((start, start + duration))
            start += step
            if len(out) >= MAX_SLOTS:
                return out
    return out


def pick(pool: PoolSpec, free_ids: Sequence[str], free_per_day: Mapping[str, int]) -> list[str]:
    """Deterministic choice of ``pool.min`` members among the free ones (spec §3 "استراتژی‌ها")."""
    members = {m.host_id: m for m in pool.members}
    candidates = [members[i] for i in free_ids if i in members]

    def load(m: PoolMember) -> float:
        return m.load / max(m.weight, 1)

    def oldest(m: PoolMember) -> float:
        return m.last_assigned_at.timestamp() if m.last_assigned_at else float("-inf")

    key: Callable[[PoolMember], tuple[Any, ...]]
    if pool.strategy == "priority":
        key = lambda m: (-m.priority, load(m), oldest(m), m.host_id)  # noqa: E731
    elif pool.strategy == "max_availability":
        key = lambda m: (free_per_day.get(m.host_id, 0), load(m), oldest(m), m.host_id)  # noqa: E731
    else:  # balanced
        key = lambda m: (load(m), oldest(m), m.host_id)  # noqa: E731
    return [m.host_id for m in sorted(candidates, key=key)[: pool.min]]


def _score(
    views: Mapping[str, _HostView], hosts: Sequence[str], start: datetime, end: datetime
) -> int:
    """How many attendees meet inside their own core hours (a 7 a.m. slot scores lower)."""
    score = 0
    for host_id in hosts:
        view = views[host_id]
        lo, hi = view.host.core_hours
        local_start, local_end = start.astimezone(view.tz), end.astimezone(view.tz)
        if (
            local_start.date() == local_end.date()
            and lo <= local_start.time()
            and local_end.time() <= hi
        ):
            score += 1
    return score


def team_spans(team: Team, views: Mapping[str, _HostView]) -> list[Interval]:
    """Where a slot of the team can start: required hours ∩ each pool's union of hours."""
    spans: list[Interval] | None = None
    for host_id in team.required:
        mine = views[host_id].working.items
        spans = list(mine) if spans is None else intersect(spans, mine)
    for pool in team.pools:
        union = merge(i for m in pool.members for i in views[m.host_id].working.items)
        spans = union if spans is None else intersect(spans, union)
    return spans or []


def free_slots(
    team: Team,
    hosts: Mapping[str, HostInput],
    rules: Rules,
    *,
    now: datetime,
    query: Interval,
) -> list[Slot]:
    """Every bookable slot of the team inside ``query``, earliest first."""
    window = bookable_window(now, rules, query)
    if window.end <= window.start:
        return []
    reach = Interval(window.start - DAY, window.end + DAY)
    views = {h: _HostView(hosts[h], reach, rules) for h in team.host_ids if h in hosts}
    if len(views) != len(team.host_ids):
        return []
    free_days: dict[str, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    candidates = grid(team_spans(team, views), rules, window)
    # first pass: which pool members are free when, for the "max availability" strategy
    free_at: dict[datetime, list[str]] = {}
    for start, end in candidates:
        ids = [h for h in views if views[h].free(start, end)]
        free_at[start] = ids
        for h in ids:
            free_days[h][start.astimezone(views[h].tz).date()] += 1
    slots: list[Slot] = []
    for start, end in candidates:
        free = set(free_at[start])
        if not all(h in free for h in team.required):
            continue
        chosen: list[str] = list(team.required)
        ok = True
        for pool in team.pools:
            have = [
                m.host_id for m in pool.members if m.host_id in free and m.host_id not in chosen
            ]
            if len(have) < pool.min:
                ok = False
                break
            per_day = {h: free_days[h][start.astimezone(views[h].tz).date()] for h in have}
            chosen.extend(pick(pool, have, per_day))
        if ok:
            slots.append(Slot(start, end, tuple(chosen), _score(views, chosen, start, end)))
    return slots


def assign(
    team: Team,
    hosts: Mapping[str, HostInput],
    rules: Rules,
    start: datetime,
    *,
    now: datetime,
    exclude: Sequence[str] = (),
) -> tuple[str, ...] | None:
    """Who attends a slot starting at ``start`` (``None`` when nobody can): the booking path
    calls it inside its transaction with fresh data, retrying with ``exclude`` on a conflict."""
    end = start + rules.duration_min * MIN
    window = bookable_window(now, rules, Interval(start, end + MIN))
    if window.start > start or end > window.end + rules.duration_min * MIN:
        return None
    reach = Interval(start - DAY, end + DAY)
    views = {h: _HostView(hosts[h], reach, rules) for h in team.host_ids if h in hosts}
    if len(views) != len(team.host_ids):
        return None
    free = {h for h, v in views.items() if h not in exclude and v.free(start, end)}
    if not all(h in free for h in team.required):
        return None
    chosen = list(team.required)
    for pool in team.pools:
        have = [m.host_id for m in pool.members if m.host_id in free and m.host_id not in chosen]
        if len(have) < pool.min:
            return None
        per_day = {h: 0 for h in have}
        chosen.extend(pick(pool, have, per_day))
    return tuple(chosen)


def explain(
    team: Team,
    hosts: Mapping[str, HostInput],
    rules: Rules,
    start: datetime,
    *,
    now: datetime,
) -> list[dict[str, str]]:
    """Why a start is not offered, as ``{code, host_id?, calendar_link_id?}``; empty when it is.

    One host reports ``busy``; in a team a busy member is ``member_busy`` with the member's id.
    A pool that still has enough free members does not block the slot, so only reasons that
    concern everyone (notice, window) and the required hosts remain.
    """
    end = start + rules.duration_min * MIN
    out: list[dict[str, str]] = []
    if start < now + rules.min_notice_min * MIN:
        out.append({"code": "min_notice"})
    if start > now + timedelta(days=rules.window_days):
        out.append({"code": "outside_window"})
    reach = Interval(start - DAY, end + DAY)
    views = {h: _HostView(hosts[h], reach, rules) for h in team.host_ids if h in hosts}
    single = len(team.host_ids) == 1
    free = {h for h, v in views.items() if v.free(start, end)}
    pooled = {
        m.host_id
        for pool in team.pools
        if sum(1 for m in pool.members if m.host_id in free) >= pool.min
        for m in pool.members
    }
    for host_id, view in views.items():
        if host_id in pooled and host_id not in team.required:
            continue
        for code in view.reasons(start, end):
            entry: dict[str, str] = {
                "code": "member_busy" if code == "busy" and not single else code
            }
            if not single:
                entry["host_id"] = host_id
            if code == "busy":
                probe = Interval(start, end)
                source = next(
                    (b.source for b in view.host.busy if b.interval.overlaps(probe)), None
                )
                if source:
                    entry["calendar_link_id"] = source
            out.append(entry)
    return out
