"""Holiday sets, sudden closures and what they do to existing bookings (spec §3 "تعطیلات رسمی و
تعطیلی ناگهانی").

Entering is separate from publishing and the two are done by two different people (the two-person
rule, enforced here, not by the UI). Publishing closes the days for every schedule that respects
them at once (the slot cache is invalidated); it never cancels a booking. Hosts see what is
affected (``impact``) and may propose a group move to their guests, or keep a booking as it is.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain.holidays import SCOPES, region_matches
from vaght_api.domain.statuses import ACTIVE
from vaght_api.domain.tz import DAY, Interval, zone
from vaght_api.errors import Problem
from vaght_api.ids import new_id
from vaght_api.models.booking import Booking, EventType, Guest
from vaght_api.models.hosting import Host, Schedule
from vaght_api.models.ops import ClosureProposal, HolidaySet, SuddenClosure
from vaght_api.problems import not_found
from vaght_api.services import availability as avail
from vaght_api.services.calendars import open_notice

CAUSES = ("pollution", "energy", "weather", "mourning", "emergency", "other")


async def enter_holiday_set(
    session: AsyncSession,
    *,
    region: str,
    year: int,
    days: list[dict[str, Any]],
    source: str,
    entered_by: str,
) -> HolidaySet:
    if not 1300 <= year <= 1500 or not region:
        raise Problem(422, "validation-error", "Invalid region or year")
    seen: set[str] = set()
    clean: list[dict[str, Any]] = []
    for d in days:
        day = date.fromisoformat(str(d["date"]))
        if day.isoformat() in seen:
            continue
        seen.add(day.isoformat())
        kind = d.get("kind", "official")
        if kind not in {"official", "lunar"}:
            raise Problem(422, "validation-error", "kind is official or lunar")
        clean.append(
            {
                "date": day.isoformat(),
                "title_fa": str(d.get("title_fa", ""))[:120],
                "title_en": str(d.get("title_en", ""))[:120],
                "kind": kind,
                "tentative": bool(d.get("tentative", False)),
            }
        )
    version = (
        await session.scalar(
            select(func.coalesce(func.max(HolidaySet.version), 0)).where(
                HolidaySet.region == region, HolidaySet.year == year
            )
        )
    ) or 0
    row = HolidaySet(
        id=new_id("hol"),
        region=region.upper(),
        year=year,
        version=version + 1,
        status="draft",
        days=sorted(clean, key=lambda x: x["date"]),
        source=source[:300],
        entered_by=entered_by,
        created_at=clock.now(),
        updated_at=clock.now(),
    )
    session.add(row)
    return row


def diff(old: Sequence[dict[str, Any]], new: Sequence[dict[str, Any]]) -> dict[str, list[str]]:
    """What a new version changes against the published one: hosts preview this before it lands."""
    a, b = {d["date"]: d for d in old}, {d["date"]: d for d in new}
    return {
        "added": sorted(set(b) - set(a)),
        "removed": sorted(set(a) - set(b)),
        "changed": sorted(k for k in set(a) & set(b) if a[k] != b[k]),
    }


async def publish_holiday_set(session: AsyncSession, row: HolidaySet, by: str) -> HolidaySet:
    if row.status != "draft":
        raise Problem(409, "invalid-transition", "Only a draft can be published")
    if row.entered_by == by:
        raise Problem(403, "two-person-rule", "A second person must publish this")
    now = clock.now()
    for old in (
        await session.scalars(
            select(HolidaySet).where(
                HolidaySet.region == row.region,
                HolidaySet.year == row.year,
                HolidaySet.status == "published",
            )
        )
    ).all():
        old.status = "superseded"
    await session.flush()
    row.status = "published"
    row.published_by = by
    row.published_at = now
    return row


async def enter_closure(
    session: AsyncSession,
    *,
    regions: list[str],
    dates: list[date],
    scopes: list[str],
    cause: str,
    source_url: str,
    announced_at: datetime,
    entered_by: str,
    title_fa: str | None = None,
) -> SuddenClosure:
    if not regions or not dates or not source_url.startswith(("http://", "https://")):
        raise Problem(
            422, "validation-error", "regions, dates and an official source_url are required"
        )
    if cause not in CAUSES or not set(scopes or ["all"]) <= set(SCOPES):
        raise Problem(422, "validation-error", "Unknown cause or scope")
    row = SuddenClosure(
        id=new_id("cls"),
        regions=[r.upper() for r in regions],
        dates=sorted(set(dates)),
        scopes=scopes or ["all"],
        cause=cause,
        source_url=source_url[:500],
        announced_at=announced_at,
        entered_by=entered_by,
        title_fa=title_fa,
        created_at=clock.now(),
        updated_at=clock.now(),
    )
    session.add(row)
    return row


async def publish_closure(session: AsyncSession, row: SuddenClosure, by: str) -> SuddenClosure:
    if row.status != "draft":
        raise Problem(409, "invalid-transition", "Only a draft can be published")
    if row.entered_by == by:
        raise Problem(403, "two-person-rule", "A second person must publish this")
    row.status = "published"
    row.published_by = by
    row.published_at = clock.now()
    return row


async def retract_closure(session: AsyncSession, row: SuddenClosure, by: str) -> SuddenClosure:
    """The notice was wrong: the days open again (their slots return) and hosts are told."""
    if row.status != "published":
        raise Problem(409, "invalid-transition", "Only a published closure can be retracted")
    row.status = "retracted"
    row.retracted_at = clock.now()
    return row


async def impacted(
    session: AsyncSession, closure: SuddenClosure, *, host_ids: Sequence[str] | None = None
) -> list[Booking]:
    """Active bookings on a closure's dates of hosts whose schedule respects it. The host-local
    day decides; nothing here cancels anything."""
    if closure.status not in {"published", "draft"}:
        return []
    first, last = min(closure.dates), max(closure.dates)
    window = Interval(
        datetime.combine(first, datetime.min.time(), tzinfo=UTC) - DAY,
        datetime.combine(last, datetime.min.time(), tzinfo=UTC) + 2 * DAY,
    )
    stmt = select(Booking).where(
        Booking.status.in_(tuple(ACTIVE)),
        Booking.start_at >= window.start,
        Booking.start_at < window.end,
    )
    if host_ids is not None:
        stmt = stmt.where(Booking.host_ids.overlap(list(host_ids)))
    bookings = (await session.scalars(stmt)).all()
    out: list[Booking] = []
    cache: dict[str, tuple[Schedule | None, Host | None]] = {}
    for b in bookings:
        for host_id in b.host_ids:
            if host_id not in cache:
                host = await session.get(Host, host_id)
                sch = await session.scalar(
                    select(Schedule).where(
                        Schedule.host_id == host_id, Schedule.is_default.is_(True)
                    )
                )
                cache[host_id] = (sch, host)
            sch, host = cache[host_id]
            if sch is None or not sch.respect_sudden_closures or not sch.region:
                continue
            if not any(region_matches(r, sch.region) for r in closure.regions) or not set(
                sch.closure_scopes
            ) & set(closure.scopes):
                continue
            local = b.start_at.astimezone(zone(sch.time_zone)).date()
            if local in closure.dates:
                out.append(b)
                break
    return out


async def alert_hosts(session: AsyncSession, closure: SuddenClosure) -> dict[str, int]:
    """One alert per affected host with the number of their bookings (idempotent per closure)."""
    per_host: dict[str, int] = {}
    for b in await impacted(session, closure):
        for host_id in b.host_ids:
            per_host[host_id] = per_host.get(host_id, 0) + 1
    for host_id, count in per_host.items():
        host = await session.get(Host, host_id)
        if host is not None:
            await open_notice(
                session,
                host.tenant_id,
                host_id,
                "closure",
                closure.id,
                {"closure_id": closure.id, "count": count, "cause": closure.cause},
                "urgent",
            )
    return per_host


async def propose_reschedule(
    session: AsyncSession, closure: SuddenClosure, booking: Booking, *, now: datetime | None = None
) -> ClosureProposal:
    """Three alternative times for one booking (the engine skips every closed day); the guest
    picks one on their manage page. Existing proposals are replaced, never stacked."""
    now = now or clock.now()
    et = await session.get(EventType, booking.event_type_id)
    if et is None or booking.status not in ACTIVE:
        raise not_found()
    plan = await avail.plan_for(session, et, duration_min=booking.duration_min, now=now)
    slots, _ = await avail.compute(
        session,
        plan,
        Interval(max(now, booking.start_at - 2 * DAY), booking.start_at + timedelta(days=21)),
        now=now,
    )
    after = [
        s for s in slots if s.start.date() not in set(closure.dates) and s.start != booking.start_at
    ]
    picks = [s for s in after if s.start > booking.start_at][:3] or after[:3]
    existing = await session.scalar(
        select(ClosureProposal).where(
            ClosureProposal.closure_id == closure.id, ClosureProposal.booking_id == booking.id
        )
    )
    stamps = [s.start.isoformat().replace("+00:00", "Z") for s in picks]
    if existing is not None:
        existing.alternatives, existing.status, existing.created_at = stamps, "proposed", now
        return existing
    proposal = ClosureProposal(
        id=new_id("cpr"),
        tenant_id=booking.tenant_id,
        closure_id=closure.id,
        booking_id=booking.id,
        host_id=booking.host_ids[0],
        status="proposed",
        alternatives=stamps,
        created_at=now,
    )
    session.add(proposal)
    return proposal


_ = Guest
