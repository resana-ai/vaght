"""Pools (interviewers of a team): members, caps, pauses and the fairness report."""

from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain.statuses import COUNTED
from vaght_api.errors import Problem
from vaght_api.models.booking import Booking, EventType, Pool, PoolMember, RoundRobinState
from vaght_api.models.hosting import CalendarLink, Host

WINDOW_DAYS = 30


async def members_view(session: AsyncSession, pool: Pool) -> list[dict[str, object]]:
    rows = (
        await session.execute(
            select(PoolMember, Host)
            .join(Host, Host.id == PoolMember.host_id)
            .where(PoolMember.pool_id == pool.id)
            .order_by(Host.display_name)
        )
    ).all()
    # "ready" = a calendar that counts as busy; coordinators see only that, never an event
    ready = set(
        (
            await session.scalars(
                select(CalendarLink.host_id).where(
                    CalendarLink.host_id.in_([host.id for _, host in rows]),
                    CalendarLink.check_conflicts.is_(True),
                    CalendarLink.status == "active",
                    CalendarLink.provider != "internal",
                )
            )
        ).all()
    )
    out: list[dict[str, object]] = []
    for member, host in rows:
        out.append(
            {
                "host_id": host.id,
                "display_name": host.display_name,
                "weight": member.weight,
                "priority": member.priority,
                "daily_cap": member.daily_cap,
                "weekly_cap": member.weekly_cap,
                "paused_until": member.paused_until,
                "no_busy": host.id not in ready,
                "no_busy_approved": member.no_busy_approved,
                "time_zone": host.time_zone,
            }
        )
    return out


async def add_member(
    session: AsyncSession,
    pool: Pool,
    host: Host,
    *,
    weight: int = 1,
    priority: int = 3,
    daily_cap: int | None = None,
    weekly_cap: int | None = None,
    approve_no_busy: bool = False,
) -> PoolMember:
    if not 1 <= weight <= 10 or not 1 <= priority <= 5:
        raise Problem(422, "validation-error", "weight is 1–10 and priority 1–5")
    existing = await session.get(PoolMember, (pool.id, host.id))
    if existing is not None:
        raise Problem(409, "conflict", "Already a member of this pool")
    member = PoolMember(
        pool_id=pool.id,
        host_id=host.id,
        tenant_id=pool.tenant_id,
        weight=weight,
        priority=priority,
        daily_cap=daily_cap,
        weekly_cap=weekly_cap,
        no_busy_approved=approve_no_busy,
    )
    session.add(member)
    session.add(
        RoundRobinState(
            pool_id=pool.id,
            host_id=host.id,
            tenant_id=pool.tenant_id,
            bookings_in_window=0,
            window_days=WINDOW_DAYS,
        )
    )
    return member


async def remove_member(session: AsyncSession, pool_id: str, host_id: str) -> None:
    await session.execute(
        delete(PoolMember).where(PoolMember.pool_id == pool_id, PoolMember.host_id == host_id)
    )
    await session.execute(
        delete(RoundRobinState).where(
            RoundRobinState.pool_id == pool_id, RoundRobinState.host_id == host_id
        )
    )


async def recompute(session: AsyncSession, pool: Pool) -> int:
    """Rebuild the fairness counters from the bookings of the last 30 days (nightly job)."""
    now = clock.now()
    since = now - timedelta(days=WINDOW_DAYS)
    types = (await session.scalars(select(EventType.id).where(EventType.pool_id == pool.id))).all()
    members = (
        await session.scalars(select(PoolMember.host_id).where(PoolMember.pool_id == pool.id))
    ).all()
    touched = 0
    for host_id in members:
        bookings = (
            (
                await session.execute(
                    select(func.count(), func.max(Booking.created_at)).where(
                        Booking.event_type_id.in_(types),
                        Booking.host_ids.contains([host_id]),
                        Booking.status.in_(COUNTED),
                        Booking.start_at >= since,
                    )
                )
            ).one()
            if types
            else (0, None)
        )
        row = await session.get(RoundRobinState, (pool.id, host_id))
        if row is None:
            row = RoundRobinState(
                pool_id=pool.id, host_id=host_id, tenant_id=pool.tenant_id, window_days=WINDOW_DAYS
            )
            session.add(row)
        row.bookings_in_window = int(bookings[0] or 0)
        if bookings[1] is not None and (
            row.last_assigned_at is None or bookings[1] > row.last_assigned_at
        ):
            row.last_assigned_at = bookings[1]
        row.recomputed_at = now
        touched += 1
    return touched


async def fairness(session: AsyncSession, pool: Pool) -> dict[str, object]:
    """Share of bookings per member against the share its weight asks for (spec §3)."""
    members = (await session.scalars(select(PoolMember).where(PoolMember.pool_id == pool.id))).all()
    state = {
        s.host_id: s
        for s in (
            await session.scalars(select(RoundRobinState).where(RoundRobinState.pool_id == pool.id))
        ).all()
    }
    total = sum(state[m.host_id].bookings_in_window for m in members if m.host_id in state)
    weights = sum(m.weight for m in members) or 1
    rows = []
    for m in members:
        got = state[m.host_id].bookings_in_window if m.host_id in state else 0
        target = total * m.weight / weights
        rows.append(
            {
                "host_id": m.host_id,
                "bookings": got,
                "weight": m.weight,
                "target": round(target, 2),
                "deviation": round(got - target, 2),
                "at_cap": bool(m.daily_cap and got >= m.daily_cap * WINDOW_DAYS),
                "last_assigned_at": state[m.host_id].last_assigned_at
                if m.host_id in state
                else None,
            }
        )
    return {"pool_id": pool.id, "window_days": WINDOW_DAYS, "total": total, "members": rows}
