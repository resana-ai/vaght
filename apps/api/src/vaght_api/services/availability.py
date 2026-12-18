"""Availability from the database: collects what the pure engine (:mod:`domain.slots`) needs.

``plan_for`` turns an event type (and, for a candidate's link, its required hosts and pools) into a
``Team``; ``load_inputs`` reads schedules, holidays, closures, busy time, blocks and caps for those
hosts; ``compute`` runs the engine. The result is cached for 60 seconds per
``(event type, window, rules version)`` and invalidated by every booking, hold, rule or busy change.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, cast

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain import slots as engine
from vaght_api.domain.holidays import Closure, HolidayDay, day_closures, region_matches
from vaght_api.domain.statuses import COUNTED
from vaght_api.domain.tz import DAY, MIN, Interval, local_days, zone
from vaght_api.errors import Problem
from vaght_api.models.booking import (
    Booking,
    EventType,
    Hold,
    HostBlock,
    Pool,
    PoolMember,
    RoundRobinState,
    SchedulingLink,
)
from vaght_api.models.hosting import (
    BusyInterval,
    CalendarLink,
    DateOverride,
    Host,
    HostSettings,
    Schedule,
)
from vaght_api.models.ops import HolidaySet, OrgClosure, SuddenClosure
from vaght_api.services.reservations import Reservation
from vaght_api.settings import get_settings
from vaght_common.jalali import to_jalali

OWN_EVENT_TOLERANCE = timedelta(seconds=60)


def hhmm(value: str) -> time:
    hours, minutes = value.split(":")[:2]
    return time(int(hours) % 24, int(minutes))


def rules_of(schedule: Schedule) -> tuple[engine.WeeklyRule, ...]:
    return tuple(
        engine.WeeklyRule(int(r["weekday"]), hhmm(r["start"]), hhmm(r["end"]))
        for r in schedule.rules
    )


def rules_for(event_type: EventType, duration_min: int | None = None) -> engine.Rules:
    settings = get_settings()
    return (
        engine.Rules(
            duration_min=duration_min or event_type.durations[0],
            step_min=event_type.slot_step_min,
            buffer_before=event_type.buffer_before,
            buffer_after=event_type.buffer_after,
            min_notice_min=event_type.min_notice_min,
            window_days=min(event_type.window_days, 180),
        )
        if settings
        else engine.Rules(duration_min=30)
    )


@dataclass(slots=True)
class Plan:
    """What it takes to offer or book one event type."""

    event_type: EventType
    team: engine.Team
    hosts: dict[str, Host]
    rules: engine.Rules
    pools: dict[str, Pool] = field(default_factory=dict)
    link: SchedulingLink | None = None

    @property
    def host_ids(self) -> tuple[str, ...]:
        return self.team.host_ids


async def plan_for(
    session: AsyncSession,
    event_type: EventType,
    *,
    duration_min: int | None = None,
    link: SchedulingLink | None = None,
    now: datetime | None = None,
) -> Plan:
    """The team of an event type: one host, a panel (required hosts) or a pool (round robin)."""
    now = now or clock.now()
    if duration_min is not None and duration_min not in event_type.durations:
        raise Problem(422, "validation-error", "Duration not offered", detail=str(duration_min))
    required: list[str] = []
    pool_specs: list[tuple[str, int]] = []
    if event_type.kind == "one_on_one" or event_type.kind == "group":
        if event_type.host_id is None:
            raise Problem(409, "conflict", "The event type has no host")
        required = [event_type.host_id]
    else:
        required = list(event_type.required_host_ids)
        if event_type.kind == "round_robin" and event_type.pool_id:
            pool_specs.append((event_type.pool_id, 1))
        pool_specs.extend(
            (str(item["pool_id"]), int(item.get("min", 1))) for item in event_type.pool_any_of or []
        )
    if link is not None:
        required = list(dict.fromkeys([*required, *link.required_host_ids]))
        pool_specs.extend(
            (str(item["pool_id"]), int(item.get("min", 1))) for item in link.pool_any_of or []
        )
    pools: dict[str, Pool] = {}
    specs: list[engine.PoolSpec] = []
    for pool_id, minimum in dict.fromkeys(pool_specs):
        pool = await session.get(Pool, pool_id)
        if pool is None:
            continue
        pools[pool_id] = pool
        members = (
            await session.scalars(select(PoolMember).where(PoolMember.pool_id == pool_id))
        ).all()
        state = {
            s.host_id: s
            for s in (
                await session.scalars(
                    select(RoundRobinState).where(RoundRobinState.pool_id == pool_id)
                )
            ).all()
        }
        specs.append(
            engine.PoolSpec(
                pool_id,
                tuple(
                    engine.PoolMember(
                        m.host_id,
                        weight=m.weight,
                        priority=m.priority,
                        load=state[m.host_id].bookings_in_window if m.host_id in state else 0,
                        last_assigned_at=state[m.host_id].last_assigned_at
                        if m.host_id in state
                        else None,
                    )
                    for m in members  # unapproved members are filtered on busy data below
                ),
                min=minimum,
                strategy=pool.strategy,  # type: ignore[arg-type]
            )
        )
    team = engine.Team(tuple(required), tuple(specs))
    rows = (
        (await session.scalars(select(Host).where(Host.id.in_(team.host_ids)))).all()
        if team.host_ids
        else []
    )
    hosts = {h.id: h for h in rows}
    if set(team.host_ids) - set(hosts):
        # a host row that is gone (deleted account): the event type has nobody to book
        team = engine.Team(
            tuple(h for h in team.required if h in hosts),
            tuple(
                engine.PoolSpec(
                    p.pool_id, tuple(m for m in p.members if m.host_id in hosts), p.min, p.strategy
                )
                for p in team.pools
            ),
        )
    return Plan(event_type, team, hosts, rules_for(event_type, duration_min), pools, link)


# --- loading ----------------------------------------------------------------------------------


def _range(value: Range[datetime]) -> Interval:
    if value.lower is None or value.upper is None:
        raise ValueError("an unbounded range is not an interval")
    return Interval(value.lower.astimezone(UTC), value.upper.astimezone(UTC))


def jalali_years(window: Interval) -> list[int]:
    first = to_jalali((window.start - DAY).astimezone(zone("Asia/Tehran")).date()).year
    last = to_jalali((window.end + DAY).astimezone(zone("Asia/Tehran")).date()).year
    return list(range(first, last + 1))


async def holiday_days(session: AsyncSession, window: Interval) -> list[tuple[str, HolidayDay]]:
    """Days of published holiday sets covering the window, tagged with their region."""
    sets = (
        await session.scalars(
            select(HolidaySet).where(
                HolidaySet.status == "published", HolidaySet.year.in_(jalali_years(window))
            )
        )
    ).all()
    out: list[tuple[str, HolidayDay]] = [
        (
            item.region,
            HolidayDay(
                date.fromisoformat(d["date"]),
                d.get("title_fa", ""),
                d.get("title_en", ""),
                d.get("kind", "official"),
                bool(d.get("tentative", False)),
            ),
        )
        for item in sets
        for d in item.days
    ]
    return out


async def published_closures(session: AsyncSession, window: Interval) -> list[Closure]:
    first = (window.start - DAY).date()
    last = (window.end + DAY).date()
    rows = (
        await session.scalars(
            select(SuddenClosure).where(
                SuddenClosure.status == "published",
                SuddenClosure.dates.overlap(
                    [first + timedelta(days=i) for i in range((last - first).days + 1)]
                ),
            )
        )
    ).all()
    return [
        Closure(r.id, tuple(r.regions), tuple(r.dates), tuple(r.scopes), r.cause, r.status)
        for r in rows
    ]


@dataclass(slots=True)
class Loaded:
    inputs: dict[str, engine.HostInput]
    stale: bool = False
    stale_hosts: list[str] = field(default_factory=list)
    unconnected: list[str] = field(default_factory=list)


async def load_inputs(
    session: AsyncSession,
    plan: Plan,
    query: Interval,
    *,
    now: datetime | None = None,
    own_link_id: str | None = None,
    ignore_booking_id: str | None = None,
    reservations: Sequence[Reservation] = (),
) -> Loaded:
    """Everything the engine needs about the plan's hosts for ``query`` (± one day)."""
    now = now or clock.now()
    reach = Interval(query.start - 2 * DAY, query.end + 2 * DAY)
    host_ids = list(plan.host_ids)
    if not host_ids:
        return Loaded({})
    et = plan.event_type
    settings = get_settings()

    schedules = (
        await session.scalars(select(Schedule).where(Schedule.host_id.in_(host_ids)))
    ).all()
    by_host: dict[str, list[Schedule]] = defaultdict(list)
    for sch in schedules:
        by_host[sch.host_id].append(sch)
    overrides: dict[str, dict[date, DateOverride]] = defaultdict(dict)
    sched_ids = [s.id for s in schedules]
    if sched_ids:
        rows = (
            await session.scalars(
                select(DateOverride).where(
                    DateOverride.schedule_id.in_(sched_ids),
                    DateOverride.date >= (reach.start - DAY).date(),
                    DateOverride.date <= (reach.end + DAY).date(),
                )
            )
        ).all()
        for row in rows:
            overrides[row.schedule_id][row.date] = row

    holidays = await holiday_days(session, reach)
    closures = await published_closures(session, reach)
    org_rows = (
        await session.scalars(select(OrgClosure).where(OrgClosure.tenant_id == et.tenant_id))
    ).all()
    team_type = et.owner_kind == "team"
    org_days = [d for c in org_rows if team_type or c.applies_to == "all_members" for d in c.dates]

    # busy time of the calendars that are sources of conflicts
    links = (
        await session.scalars(
            select(CalendarLink).where(
                CalendarLink.host_id.in_(host_ids),
                CalendarLink.check_conflicts.is_(True),
                CalendarLink.status != "revoked",
            )
        )
    ).all()
    link_host = {link.id: link.host_id for link in links}
    busy_rows = (
        (
            await session.execute(
                select(BusyInterval.calendar_link_id, BusyInterval.during).where(
                    BusyInterval.calendar_link_id.in_(list(link_host)),
                    BusyInterval.during.overlaps(Range(reach.start, reach.end)),
                )
            )
        ).all()
        if link_host
        else []
    )

    # internal blocks: bookings and holds (own link's holds do not block the candidate)
    own_holds: set[str] = set()
    if own_link_id:
        own_holds = set(
            (
                await session.scalars(select(Hold.id).where(Hold.scheduling_link_id == own_link_id))
            ).all()
        )
    block_rows = (
        await session.scalars(
            select(HostBlock).where(
                HostBlock.host_id.in_(host_ids),
                HostBlock.active.is_(True),
                HostBlock.blocked.overlaps(Range(reach.start, reach.end)),
                or_(HostBlock.expires_at.is_(None), HostBlock.expires_at > now),
            )
        )
    ).all()

    # counted bookings for the caps and for "our own event is in the calendar" matching
    counted = (
        await session.scalars(
            select(Booking).where(
                Booking.host_ids.overlap(host_ids),
                Booking.status.in_(COUNTED),
                Booking.start_at >= reach.start - 8 * DAY,
                Booking.start_at < reach.end + 8 * DAY,
            )
        )
    ).all()
    settings_rows = {
        s.host_id: s
        for s in (
            await session.scalars(select(HostSettings).where(HostSettings.host_id.in_(host_ids)))
        ).all()
    }
    members = (
        {
            (m.pool_id, m.host_id): m
            for m in (
                await session.scalars(
                    select(PoolMember).where(PoolMember.pool_id.in_(list(plan.pools)))
                )
            ).all()
        }
        if plan.pools
        else {}
    )

    inputs: dict[str, engine.HostInput] = {}
    stale_hosts: list[str] = []
    unconnected: list[str] = []
    for host_id in host_ids:
        host = plan.hosts[host_id]
        mine = by_host.get(host_id, [])
        base = next((s for s in mine if et.schedule_id and s.id == et.schedule_id), None) or next(
            (s for s in mine if s.is_default), mine[0] if mine else None
        )
        tz = (base.time_zone if base else None) or host.time_zone
        periods = tuple(
            engine.Period(s.active_from, s.active_to, rules_of(s))
            for s in mine
            if not s.is_default
            and s.active_from
            and s.active_to
            and s.id != (base.id if base else "")
        )
        merged_overrides: dict[date, engine.DateOverride] = {}
        for sch in ([base] if base else []) + [
            s for s in mine if s.id != (base.id if base else "")
        ]:
            for day, row in overrides.get(sch.id, {}).items():
                merged_overrides.setdefault(
                    day,
                    engine.DateOverride(
                        cast("Literal['closed', 'add', 'replace']", row.kind),
                        tuple((hhmm(i["start"]), hhmm(i["end"])) for i in row.intervals),
                    ),
                )
        region = base.region if base else None
        day_set = {
            h.day: h
            for r, h in holidays
            if base is None or base.respect_holidays
            if region and region_matches(r, region)
        }
        host_closures = day_closures(
            region=region,
            holidays=day_set.values(),
            closures=closures,
            respect_sudden=bool(base and base.respect_sudden_closures),
            scopes=tuple(base.closure_scopes) if base else ("all",),
            org_days=org_days,
        )
        # busy of this host's calendars, minus the events Vaght itself wrote there
        own = [
            b
            for b in counted
            if host_id in b.host_ids and b.calendar_write == "ok" and b.id != ignore_booking_id
        ]
        busy: list[engine.Busy] = []
        for link_id, during in busy_rows:
            if link_host.get(link_id) != host_id:
                continue
            span = _range(during)
            if any(
                abs(span.start - b.start_at) <= OWN_EVENT_TOLERANCE
                and abs(span.end - b.end_at) <= OWN_EVENT_TOLERANCE
                for b in own
            ):
                continue
            busy.append(engine.Busy(span, link_id))
        blocks = [
            engine.Block(_range(r.blocked), r.source, r.source_id)  # type: ignore[arg-type]
            for r in block_rows
            if r.host_id == host_id
            and not (r.source == "hold" and r.source_id in own_holds)
            and not (r.source == "booking" and r.source_id == ignore_booking_id)
        ]
        blocks.extend(
            engine.Block(
                Interval(res.start - et.buffer_before * MIN, res.end + et.buffer_after * MIN),
                "reservation",
                res.id,
            )
            for res in reservations
            if host_id in res.host_ids
        )
        # caps: this event type per host, the host's whole day, and a pool member's own limits
        tzinfo = zone(tz)
        day_counts: dict[date, int] = defaultdict(int)
        week_counts: dict[date, int] = defaultdict(int)
        all_days: dict[date, int] = defaultdict(int)
        from vaght_api.domain.tz import week_start

        for b in counted:
            if host_id not in b.host_ids or b.id == ignore_booking_id:
                continue
            local = b.start_at.astimezone(tzinfo).date()
            all_days[local] += 1
            if b.event_type_id == et.id:
                day_counts[local] += 1
                week_counts[week_start(local)] += 1
        caps: list[engine.CapSpec] = []
        if et.daily_cap or et.weekly_cap:
            caps.append(
                engine.CapSpec(et.daily_cap, et.weekly_cap, dict(day_counts), dict(week_counts))
            )
        host_settings = settings_rows.get(host_id)
        if host_settings is not None and host_settings.max_per_day:
            caps.append(engine.CapSpec(host_settings.max_per_day, None, dict(all_days), {}))
        paused: datetime | None = None
        for pool_id in plan.pools:
            member = members.get((pool_id, host_id))
            if member is None:
                continue
            paused = member.paused_until or paused
            if member.daily_cap or member.weekly_cap:
                pool_types = {et.id}
                days: dict[date, int] = defaultdict(int)
                weeks: dict[date, int] = defaultdict(int)
                for b in counted:
                    if (
                        host_id in b.host_ids
                        and b.event_type_id in pool_types
                        and b.id != ignore_booking_id
                    ):
                        local = b.start_at.astimezone(tzinfo).date()
                        days[local] += 1
                        weeks[week_start(local)] += 1
                caps.append(
                    engine.CapSpec(member.daily_cap, member.weekly_cap, dict(days), dict(weeks))
                )
        # calendar freshness
        host_links = [link for link in links if link.host_id == host_id and link.status == "active"]
        policy = (
            et.stale_calendar_policy
            or (
                host_settings.stale_calendar_policy
                if host_settings and et.kind == "one_on_one"
                else None
            )
            or ("accept" if et.kind == "one_on_one" else "block")
        )
        limit = timedelta(
            hours=settings.stale_accept_hours if policy == "accept" else settings.stale_block_hours
        )
        for link in host_links:
            if link.provider == "internal":
                continue
            if link.last_synced_at is None or now - link.last_synced_at > limit:
                stale_hosts.append(host_id)
                break
        if not host_links and any(
            link.provider != "internal" and link.status == "error"
            for link in links
            if link.host_id == host_id
        ):
            stale_hosts.append(host_id)
        if not [link for link in links if link.host_id == host_id]:
            unconnected.append(host_id)
        inputs[host_id] = engine.HostInput(
            host_id=host_id,
            tz=tz,
            rules=rules_of(base) if base else (),
            periods=periods,
            overrides=merged_overrides,
            closures=host_closures,
            busy=tuple(busy),
            blocks=tuple(blocks),
            caps=tuple(caps),
            paused_until=paused,
        )
    return Loaded(inputs, bool(stale_hosts), sorted(set(stale_hosts)), unconnected)


async def compute(
    session: AsyncSession,
    plan: Plan,
    query: Interval,
    *,
    now: datetime | None = None,
    own_link_id: str | None = None,
    reservations: Sequence[Reservation] = (),
) -> tuple[list[engine.Slot], Loaded]:
    now = now or clock.now()
    if (query.end - query.start) > timedelta(days=45):
        raise Problem(422, "validation-error", "Range too long", detail="at most 45 days")
    loaded = await load_inputs(
        session, plan, query, now=now, own_link_id=own_link_id, reservations=reservations
    )
    slots = engine.free_slots(plan.team, loaded.inputs, plan.rules, now=now, query=query)
    return slots, loaded


def group_by_day(slots: Sequence[engine.Slot], tz: str) -> Mapping[date, list[engine.Slot]]:
    out: dict[date, list[engine.Slot]] = defaultdict(list)
    tzinfo = zone(tz)
    for slot in slots:
        out[slot.start.astimezone(tzinfo).date()].append(slot)
    return out


def month_window(first: date, last: date, tz: str) -> Interval:
    tzinfo = zone(tz)
    start = datetime.combine(first, time(0), tzinfo=tzinfo).astimezone(UTC)
    end = datetime.combine(last + timedelta(days=1), time(0), tzinfo=tzinfo).astimezone(UTC)
    return Interval(start, end)


_ = (and_, func, local_days)
