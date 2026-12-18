"""The loops of vaght-sync (spec §4 "کارهای پس‌زمینه"): poll calendars for busy time, write and
delete the events Vaght made, keep the busy cache clean, finish Sohbat rooms, detect conflicts.

Each loop handles a bounded batch per tick with ``FOR UPDATE SKIP LOCKED`` so several replicas
(KEDA scales them on lag) share the work, and every item runs in its own transaction: one broken
calendar never blocks the others. Only free/busy start and end are read; no event title or
attendee of anyone else's meeting is ever requested.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

import structlog
from prometheus_client import Counter, Gauge
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from vaght_api import clock
from vaght_api.db import SessionMaker, rows_affected, system_session
from vaght_api.domain.statuses import ACTIVE
from vaght_api.models.booking import Booking, EventType, Guest
from vaght_api.models.hosting import (
    BusyInterval,
    CalendarLink,
    CalendarWrite,
    Host,
    HostSettings,
)
from vaght_api.platform import Platform
from vaght_api.services import calendars as cal
from vaght_api.services.common import unseal
from vaght_api.services.reminders import queue_message
from vaght_api.services.sohbat import reserve_booking_room
from vaght_api.settings import Settings

log = structlog.get_logger()

POLLS = Counter("vaght_sync_polls_total", "Calendar polls", ["provider", "outcome"])
WRITES = Counter("vaght_sync_writes_total", "Calendar event writes", ["action", "outcome"])
CONFLICTS = Counter("vaght_sync_conflicts_total", "Bookings a new external event overlaps")
LAG = Gauge("vaght_sync_oldest_due_seconds", "How late the oldest due calendar poll is")
BATCH = 20
PER_PROVIDER = 4  # concurrent calls per provider (each has its own limits and backoff)


@dataclass
class Context:
    settings: Settings
    sessionmaker: SessionMaker
    platform: Platform
    gateway: cal.CalendarGateway


async def poll_calendars(ctx: Context) -> int:
    """Read busy time of due calendars (5 minutes for an active host, 30 for an idle one)."""
    now = clock.now()
    async with system_session(ctx.sessionmaker) as session:
        rows = (
            await session.scalars(
                select(CalendarLink)
                .where(
                    CalendarLink.status.in_(("active", "error")),
                    CalendarLink.provider != "internal",
                    or_(CalendarLink.next_poll_at.is_(None), CalendarLink.next_poll_at <= now),
                )
                .order_by(CalendarLink.next_poll_at.nulls_first())
                .limit(BATCH)
            )
        ).all()
        oldest = min((link.next_poll_at for link in rows if link.next_poll_at), default=None)
        LAG.set((now - oldest).total_seconds() if oldest else 0)
        due = [link.id for link in rows]
    semaphores: dict[str, asyncio.Semaphore] = {}

    async def one(link_id: str) -> int:
        async with system_session(ctx.sessionmaker) as session:
            link = await session.get(CalendarLink, link_id, with_for_update={"skip_locked": True})
            if link is None or (link.next_poll_at and link.next_poll_at > clock.now()):
                return 0
            host = await session.get(Host, link.host_id)
            if host is None:
                return 0
            sem = semaphores.setdefault(link.provider, asyncio.Semaphore(PER_PROVIDER))
            async with sem:
                recent = await session.scalar(
                    select(func.count())
                    .select_from(Booking)
                    .where(
                        Booking.host_ids.contains([host.id]),
                        or_(Booking.created_at > now - timedelta(days=30), Booking.start_at > now),
                    )
                )
                n = await cal.refresh_busy(
                    session,
                    ctx.gateway,
                    ctx.settings,
                    link,
                    host,
                    now=clock.now(),
                    active=bool(recent),
                )
            POLLS.labels(link.provider, "ok" if link.status == "active" else link.status).inc()
            if link.status == "active":
                CONFLICTS.inc(len(await cal.detect_conflicts(session, link, host)))
            return n

    results = await asyncio.gather(*(one(i) for i in due), return_exceptions=True)
    for r in results:
        if isinstance(r, Exception):
            log.warning("poll_failed", error=repr(r)[:200])
    return len(due)


async def process_writes(ctx: Context) -> int:
    """Create and delete the external events of bookings, with backoff for up to 24 hours."""
    now = clock.now()
    async with system_session(ctx.sessionmaker) as session:
        ids = (
            await session.scalars(
                select(CalendarWrite.id)
                .where(CalendarWrite.status == "pending", CalendarWrite.next_attempt_at <= now)
                .order_by(CalendarWrite.next_attempt_at)
                .limit(BATCH)
            )
        ).all()
    done = 0
    for write_id in ids:
        try:
            done += await _write_one(ctx, write_id)
        except Exception:  # isolated: the next write still runs
            log.exception("write_failed", write_id=write_id)
    return done


async def _write_one(ctx: Context, write_id: str) -> int:
    async with system_session(ctx.sessionmaker) as session:
        write = await session.get(CalendarWrite, write_id, with_for_update={"skip_locked": True})
        if write is None or write.status != "pending":
            return 0
        now = clock.now()
        # Serialize event creation with cancellation and other hosts' writes. A cancel can now
        # see the committed external event ID and queue its deletion even during a slow request.
        booking = await session.get(Booking, write.booking_id, with_for_update=True)
        link = await session.get(CalendarLink, write.calendar_link_id)
        host = await session.get(Host, write.host_id)
        managed_zoom = bool(
            booking
            and link
            and booking.location_kind == "zoom_managed"
            and link.provider == "internal"
        )
        if (
            booking is None
            or link is None
            or host is None
            or link.status not in {"active", "error"}
            or link.host_id != host.id
            or host.id not in booking.host_ids
            or not (booking.tenant_id == link.tenant_id == host.tenant_id == write.tenant_id)
            or (write.action != "delete" and not link.write_target and not managed_zoom)
        ):
            write.status = "failed"
            write.last_error = "calendar or booking gone"
            if booking and write.action == "create":
                booking.calendar_write = "failed"
            return 0
        key = f"vaght{booking.id}"
        if len(booking.host_ids) > 1:
            key += f"-{link.id}"
        try:
            if managed_zoom:
                deleting = write.action == "delete"
                if not deleting and booking.status != "confirmed":
                    write.status = "done"
                    return 0
                conference = await cal.zoom_request(
                    ctx.platform, booking, host, cancel=deleting, meeting_id=write.external_event_id
                )
                if conference is None:
                    booking.external_event_ids = {
                        k: v for k, v in booking.external_event_ids.items() if k != link.id
                    }
                else:
                    booking.external_event_ids = {
                        **booking.external_event_ids,
                        link.id: conference.event_id,
                    }
                    booking.location_detail = {
                        **(booking.location_detail or {}),
                        "url": conference.meet_url,
                    }
                    booking.calendar_write = "ok"
                    await queue_message(session, booking, "confirmed", "guest", channel="sms")
                await cal.close_notice(session, host.id, "write_failed", booking.id)
            elif write.action in {"create", "copy"}:
                if booking.status != "confirmed":
                    write.status = "done"
                    return 0
                if write.action == "copy" and not (booking.location_detail or {}).get("url"):
                    if booking.calendar_write == "failed" or now >= write.give_up_at:
                        write.status = "failed"
                        write.last_error = "conference unavailable"
                    else:
                        write.next_attempt_at = now + timedelta(seconds=10)
                    return 0
                et = await session.get(EventType, booking.event_type_id)
                guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
                hs = await session.get(HostSettings, host.id)
                attendees = [
                    e
                    for e in [
                        unseal(booking.tenant_id, guest.email_enc)
                        if guest and hs and hs.guest_as_attendee
                        else None
                    ]
                    if e
                ]
                detail = booking.location_detail or {}
                where = str(detail.get("address") or detail.get("url") or "")
                result = await ctx.gateway.write_event(
                    link,
                    host,
                    key=key,
                    summary=cal.event_summary(
                        et.title if et else "", guest.name if guest else None
                    ),
                    start=booking.start_at,
                    end=booking.end_at,
                    location=where,
                    description=f"{str(ctx.settings.web_url).rstrip('/')}/app/bookings/{booking.id}",
                    attendees=attendees,
                    meet=booking.location_kind == "meet"
                    and write.action == "create"
                    and link.provider == "google",
                )
                booking.external_event_ids = {
                    **booking.external_event_ids,
                    link.id: result.event_id,
                }
                booking.calendar_write = "ok"
                if result.meet_url and booking.location_kind == "meet":
                    booking.location_detail = {**detail, "url": result.meet_url}
                    await queue_message(session, booking, "confirmed", "guest", channel="sms")
                await cal.close_notice(session, host.id, "write_failed", booking.id)
            else:
                event_id = write.external_event_id
                if event_id or link.provider == "google":
                    await ctx.gateway.delete_event(link, host, event_id, key=key)
                booking.external_event_ids = {
                    k: v for k, v in booking.external_event_ids.items() if k != link.id
                }
            write.status = "done"
            write.attempts += 1
            WRITES.labels(write.action, "ok").inc()
            return 1  # noqa: TRY300 - the excepts below handle the provider failing, not this
        except cal.NotConnected:
            await cal.mark_revoked(session, link, "connection_missing")
            write.status = "failed"
            write.last_error = "not connected"
            if write.action == "create":
                booking.calendar_write = "failed"
            WRITES.labels(write.action, "not_connected").inc()
        except cal.ProviderDown as exc:
            write.attempts += 1
            write.last_error = str(exc)[:300]
            WRITES.labels(write.action, "retry").inc()
            if now >= write.give_up_at:
                write.status = "failed"
                if write.action == "create":
                    booking.calendar_write = "failed"
                    if await cal.open_notice(
                        session,
                        booking.tenant_id,
                        host.id,
                        "write_failed",
                        booking.id,
                        {"booking_id": booking.id, "calendar_link_id": link.id},
                        "warning",
                    ):
                        await queue_message(session, booking, "host_write_failed", "host")
                WRITES.labels(write.action, "gave_up").inc()
            else:
                write.next_attempt_at = now + cal.backoff(write.attempts)
        return 0


async def retry_rooms(ctx: Context) -> int:
    """A Sohbat room that could not be made while the guest waited: try again; on success the
    guest gets the confirmation again with the link."""
    if not ctx.settings.sohbat_enabled:
        return 0
    now = clock.now()
    async with system_session(ctx.sessionmaker) as session:
        rows = (
            await session.scalars(
                select(Booking)
                .where(
                    Booking.location_kind == "sohbat",
                    Booking.sohbat_session_id.is_(None),
                    Booking.status.in_(tuple(ACTIVE)),
                    Booking.start_at > now,
                )
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        made = 0
        for booking in rows:
            et = await session.get(EventType, booking.event_type_id)
            if et is None or not booking.host_ids:
                continue
            host = await session.get(Host, booking.host_ids[0])
            if host is not None and await reserve_booking_room(
                ctx.settings, ctx.platform, booking, et, host
            ):
                await queue_message(session, booking, "confirmed", "guest", channel="sms")
                made += 1
        return made


async def clean_busy(ctx: Context) -> int:
    """Hourly: busy periods past their horizon and everything of a revoked calendar go (within an hour)."""
    async with system_session(ctx.sessionmaker) as session:
        old = await session.execute(
            delete(BusyInterval).where(
                func.upper(BusyInterval.during) < clock.now() - timedelta(hours=1)
            )
        )
        revoked = await session.execute(
            delete(BusyInterval).where(
                BusyInterval.calendar_link_id.in_(
                    select(CalendarLink.id).where(CalendarLink.status == "revoked")
                )
            )
        )
        return rows_affected(old) + rows_affected(revoked)


LOOPS: list[tuple[str, float, Callable[[Context], Awaitable[int]]]] = [
    ("poll_calendars", 15.0, poll_calendars),
    ("process_writes", 5.0, process_writes),
    ("retry_rooms", 60.0, retry_rooms),
    ("clean_busy", 3600.0, clean_busy),
]

_ = IntegrityError
