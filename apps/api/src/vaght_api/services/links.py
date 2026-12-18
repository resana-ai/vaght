"""One-time scheduling links and holds (spec §3 "پنل مصاحبه، لینک یک‌بارمصرف و hold").

A coordinator (or a pipeline through ``create_scheduling_link``) makes a link for a candidate:
``/l/{token}``, 128 random bits, used up atomically. Up to three times are *held* for 24 hours
(at most 72 from creation): held times are busy for everyone else, and the candidate choosing one
turns it into the booking and frees the others. A link nobody used by its deadline expires, frees
its holds and publishes ``vaght.scheduling_link.expired`` with the ``external_ref`` it was given.
"""

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain import slots as engine
from vaght_api.domain.tokens import hash_token, new_token
from vaght_api.domain.tz import DAY, MIN, Interval
from vaght_api.errors import Problem
from vaght_api.ids import new_id
from vaght_api.models.booking import EventType, Hold, HostBlock, LinkPreference, SchedulingLink
from vaght_api.problems import not_found
from vaght_api.services import availability as avail
from vaght_api.services.common import bind_tenant, find_across_tenants, lock_hosts, seal, unseal
from vaght_api.services.events import publish
from vaght_api.settings import get_settings

MAX_USES, MAX_EXPIRY_DAYS, MAX_HOLDS, MAX_HOLD_HOURS = 5, 30, 3, 72
ACTIVE_HOLDS_PER_HOST = 20
HOLD_SHARE = 0.4  # of a host's working time in the next 7 days
MAX_SENDS = 3


@dataclass(slots=True)
class MadeLink:
    link: SchedulingLink
    token: str
    holds: list[Hold]

    @property
    def url(self) -> str:
        return f"{str(get_settings().web_url).rstrip('/')}/l/{self.token}"


def link_url(token: str) -> str:
    return f"{str(get_settings().web_url).rstrip('/')}/l/{token}"


async def _hold_limits(
    session: AsyncSession, plan: avail.Plan, hosts: tuple[str, ...], add_minutes: int, now: datetime
) -> None:
    week = Interval(now, now + 7 * DAY)
    loaded = await avail.load_inputs(session, plan, week, now=now)
    for host_id in hosts:
        count = await session.scalar(
            select(func.count())
            .select_from(HostBlock)
            .where(
                HostBlock.host_id == host_id,
                HostBlock.source == "hold",
                HostBlock.active.is_(True),
                HostBlock.expires_at > now,
            )
        )
        if (count or 0) >= ACTIVE_HOLDS_PER_HOST:
            raise Problem(409, "hold-limit", "Too many active holds", host_id=host_id)
        working = sum(i.minutes for i in engine.working_intervals(loaded.inputs[host_id], week))
        held = await session.scalar(
            select(
                func.coalesce(
                    func.sum(
                        func.extract(
                            "epoch", func.upper(HostBlock.blocked) - func.lower(HostBlock.blocked)
                        )
                        / 60
                    ),
                    0,
                )
            ).where(
                HostBlock.host_id == host_id,
                HostBlock.source == "hold",
                HostBlock.active.is_(True),
                HostBlock.expires_at > now,
            )
        )
        if working and (float(held or 0) + add_minutes) > HOLD_SHARE * working:
            raise Problem(
                409, "hold-limit", "Holds would take too much of the working week", host_id=host_id
            )


def propose(slots: list[engine.Slot], count: int) -> list[engine.Slot]:
    """Up to ``count`` times for one candidate: the best-scored of different days first, so the
    three options differ; then the earliest remaining."""
    by_day: dict[Any, list[engine.Slot]] = defaultdict(list)
    for slot in slots:
        by_day[slot.start.date()].append(slot)
    best = [
        max(day, key=lambda s: (s.score, -s.start.timestamp())) for _, day in sorted(by_day.items())
    ]
    picked = best[:count]
    if len(picked) < count:
        rest = [s for s in slots if s not in picked]
        picked += rest[: count - len(picked)]
    return sorted(picked, key=lambda s: s.start)


async def create_link(
    session: AsyncSession,
    *,
    event_type: EventType,
    created_by: str,
    prefill: dict[str, Any] | None = None,
    required_host_ids: list[str] | None = None,
    pool_any_of: list[dict[str, Any]] | None = None,
    hold_count: int = 0,
    hold_ttl_hours: int = 24,
    hold_from: datetime | None = None,
    hold_to: datetime | None = None,
    max_uses: int = 1,
    expires_in_days: int = 7,
    external_ref: str | None = None,
    source: str = "api",
    agent_run_id: str | None = None,
    now: datetime | None = None,
) -> MadeLink:
    now = now or clock.now()
    if not 0 <= hold_count <= MAX_HOLDS or not 1 <= hold_ttl_hours <= MAX_HOLD_HOURS:
        raise Problem(422, "validation-error", "holds: count 0–3, ttl_hours 1–72")
    if not 1 <= max_uses <= MAX_USES or not 1 <= expires_in_days <= MAX_EXPIRY_DAYS:
        raise Problem(422, "validation-error", "max_uses 1–5, expires_in_days 1–30")
    if event_type.kind == "group" or event_type.status == "archived":
        raise Problem(409, "invalid-transition", "This event type cannot have links")
    token = new_token(32)
    link = SchedulingLink(
        id=new_id("lnk"),
        tenant_id=event_type.tenant_id,
        event_type_id=event_type.id,
        token_hash=hash_token(token),
        token_enc=seal(event_type.tenant_id, token),
        created_by=created_by,
        prefill_enc=seal(event_type.tenant_id, json.dumps(prefill, ensure_ascii=False))
        if prefill
        else None,
        required_host_ids=list(required_host_ids or []),
        pool_any_of=list(pool_any_of or []),
        max_uses=max_uses,
        expires_at=now + timedelta(days=expires_in_days),
        external_ref=external_ref,
        hold_ttl_hours=hold_ttl_hours,
        source=source,
        agent_run_id=agent_run_id,
        created_at=now,
        updated_at=now,
    )
    session.add(link)
    await session.flush()
    holds: list[Hold] = []
    if hold_count:
        plan = await avail.plan_for(session, event_type, link=link, now=now)
        window = Interval(hold_from or now, hold_to or now + 7 * DAY)
        slots, _ = await avail.compute(session, plan, window, now=now, own_link_id=link.id)
        chosen = propose(slots, hold_count)
        if not chosen:
            raise Problem(409, "slot-unavailable", "No free time to hold in that range")
        await _hold_limits(
            session,
            plan,
            plan.host_ids,
            int(sum((s.end - s.start).total_seconds() / 60 for s in chosen)),
            now,
        )
        max_until = now + timedelta(hours=MAX_HOLD_HOURS)
        await lock_hosts(session, [h for slot in chosen for h in slot.hosts])
        for slot in chosen:
            hold = Hold(
                id=new_id("hld"),
                tenant_id=event_type.tenant_id,
                scheduling_link_id=link.id,
                event_type_id=event_type.id,
                host_ids=list(slot.hosts),
                start_at=slot.start,
                end_at=slot.end,
                expires_at=min(now + timedelta(hours=hold_ttl_hours), max_until, link.expires_at),
                max_expires_at=max_until,
                created_by=created_by,
                created_at=now,
                updated_at=now,
            )
            try:
                async with session.begin_nested():
                    session.add(hold)
                    await session.flush()
                    await _block_hold(session, hold, event_type)
            except IntegrityError as exc:  # somebody took it a moment ago: skip it
                if "ex_host_blocks_no_overlap" not in str(exc.orig):
                    raise
                continue
            holds.append(hold)
        if not holds:
            raise Problem(409, "slot-unavailable", "The times were taken while holding them")
    return MadeLink(link, token, holds)


async def _block_hold(session: AsyncSession, hold: Hold, et: EventType) -> None:
    await session.execute(
        text(
            "UPDATE host_blocks SET active = false WHERE source = 'hold' AND active AND expires_at <= :now "
            "AND host_id = ANY(:hosts) AND blocked && tstzrange(:lo, :hi, '[)')"
        ),
        {
            "now": clock.now(),
            "hosts": hold.host_ids,
            "lo": hold.start_at - et.buffer_before * MIN,
            "hi": hold.end_at + et.buffer_after * MIN,
        },
    )
    for host_id in hold.host_ids:
        session.add(
            HostBlock(
                tenant_id=hold.tenant_id,
                host_id=host_id,
                blocked=Range(
                    hold.start_at - et.buffer_before * MIN,
                    hold.end_at + et.buffer_after * MIN,
                    bounds="[)",
                ),
                source="hold",
                source_id=hold.id,
                active=True,
                expires_at=hold.expires_at,
            )
        )
    await session.flush()


async def extend_hold(
    session: AsyncSession, hold: Hold, *, hours: int, now: datetime | None = None
) -> Hold:
    """Longer, never beyond 72 hours from the link's creation (``hold.max_expires_at``)."""
    now = now or clock.now()
    if hold.status != "active":
        raise Problem(409, "invalid-transition", "The hold is not active")
    target = min(max(hold.expires_at, now) + timedelta(hours=hours), hold.max_expires_at)
    hold.expires_at = target
    hold.notified_expiring = False
    await session.execute(
        update(HostBlock)
        .where(HostBlock.source == "hold", HostBlock.source_id == hold.id)
        .values(expires_at=target)
    )
    return hold


async def release_hold(session: AsyncSession, hold: Hold, status: str = "released") -> None:
    hold.status = status
    await session.execute(
        update(HostBlock)
        .where(HostBlock.source == "hold", HostBlock.source_id == hold.id)
        .values(active=False)
    )


async def revoke(session: AsyncSession, link: SchedulingLink, now: datetime | None = None) -> None:
    if link.status != "active":
        raise Problem(409, "invalid-transition", "The link is not active")
    link.status = "revoked"
    link.closed_at = now or clock.now()
    for hold in (
        await session.scalars(
            select(Hold).where(Hold.scheduling_link_id == link.id, Hold.status == "active")
        )
    ).all():
        await release_hold(session, hold)


async def expire_due(session: AsyncSession, now: datetime | None = None) -> int:
    """Links past their deadline: ``expired``, holds freed, one event each (idempotent)."""
    now = now or clock.now()
    links = (
        await session.scalars(
            select(SchedulingLink)
            .where(SchedulingLink.status == "active", SchedulingLink.expires_at <= now)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for link in links:
        link.status = "expired"
        link.closed_at = now
        for hold in (
            await session.scalars(
                select(Hold).where(Hold.scheduling_link_id == link.id, Hold.status == "active")
            )
        ).all():
            await release_hold(session, hold, "expired")
        if link.uses == 0:
            publish(
                session,
                "vaght.scheduling_link.expired",
                tenant_id=link.tenant_id,
                scheduling_link_id=link.id,
                event_type_id=link.event_type_id,
                external_ref=link.external_ref,
            )
    return len(links)


async def expire_holds(session: AsyncSession, now: datetime | None = None) -> int:
    now = now or clock.now()
    holds = (
        await session.scalars(select(Hold).where(Hold.status == "active", Hold.expires_at <= now))
    ).all()
    for hold in holds:
        await release_hold(session, hold, "expired")
    return len(holds)


async def by_token(
    session: AsyncSession, token: str, *, must_be_active: bool = True, consume: bool = False
) -> SchedulingLink:
    link = await find_across_tenants(
        session, select(SchedulingLink).where(SchedulingLink.token_hash == hash_token(token))
    )
    if link is None:
        raise not_found()
    await bind_tenant(session, link.tenant_id)
    # The initial tenant lookup may predate another transaction's selection. Serialize
    # consumption and refresh the identity map before checking the use count.
    link = await session.get(
        SchedulingLink, link.id, with_for_update=consume, populate_existing=consume
    )
    if link is None or (
        must_be_active
        and (
            link.status != "active" or link.expires_at <= clock.now() or link.uses >= link.max_uses
        )
    ):
        raise Problem(410, "link-unavailable", "This link has expired, been used or been revoked")
    return link


def prefill_of(link: SchedulingLink) -> dict[str, Any]:
    raw = unseal(link.tenant_id, link.prefill_enc)
    return dict(json.loads(raw)) if raw else {}


def token_of(link: SchedulingLink) -> str | None:
    return unseal(link.tenant_id, link.token_enc)


async def add_preference(
    session: AsyncSession,
    link: SchedulingLink,
    windows: list[dict[str, str]],
    now: datetime | None = None,
) -> LinkPreference:
    if not 1 <= len(windows) <= 3:
        raise Problem(422, "validation-error", "One to three windows")
    clean: list[dict[str, str]] = []
    for w in windows:
        lo = datetime.fromisoformat(w["start"].replace("Z", "+00:00")).astimezone(UTC)
        hi = datetime.fromisoformat(w["end"].replace("Z", "+00:00")).astimezone(UTC)
        if hi <= lo or hi - lo > timedelta(days=14):
            raise Problem(422, "validation-error", "Invalid window")
        clean.append(
            {
                "start": lo.isoformat().replace("+00:00", "Z"),
                "end": hi.isoformat().replace("+00:00", "Z"),
            }
        )
    pref = LinkPreference(
        id=new_id("lpf"),
        tenant_id=link.tenant_id,
        scheduling_link_id=link.id,
        windows=clean,
        submitted_at=now or clock.now(),
    )
    session.add(pref)
    return pref


async def create_hold(
    session: AsyncSession,
    *,
    event_type: EventType,
    start: datetime,
    host_ids: list[str] | None,
    ttl_hours: int,
    created_by: str,
    now: datetime | None = None,
) -> Hold:
    """A hold with no link: a coordinator keeps a time for somebody while talking to them."""
    now = now or clock.now()
    plan = await avail.plan_for(session, event_type, now=now)
    loaded = await avail.load_inputs(session, plan, Interval(start - DAY, start + 2 * DAY), now=now)
    rules = engine.Rules(
        plan.rules.duration_min,
        plan.rules.step_min,
        plan.rules.buffer_before,
        plan.rules.buffer_after,
        0,
        365,
    )
    chosen = engine.assign(plan.team, loaded.inputs, rules, start, now=now)
    if chosen is None:
        raise Problem(409, "slot-unavailable", "This time is not free")
    hosts = [h for h in chosen if not host_ids or h in host_ids] or list(chosen)
    await _hold_limits(session, plan, tuple(hosts), plan.rules.duration_min, now)
    max_until = now + timedelta(hours=MAX_HOLD_HOURS)
    hold = Hold(
        id=new_id("hld"),
        tenant_id=event_type.tenant_id,
        event_type_id=event_type.id,
        host_ids=hosts,
        start_at=start,
        end_at=start + plan.rules.duration_min * MIN,
        expires_at=min(now + timedelta(hours=ttl_hours), max_until),
        max_expires_at=max_until,
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    try:
        async with session.begin_nested():
            await lock_hosts(session, hold.host_ids)
            session.add(hold)
            await session.flush()
            await _block_hold(session, hold, event_type)
    except IntegrityError as exc:
        if "ex_host_blocks_no_overlap" not in str(exc.orig):
            raise
        raise Problem(409, "slot-unavailable", "This time was just taken") from exc
    return hold
