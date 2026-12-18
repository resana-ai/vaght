"""Calendars: the providers behind a connected calendar, busy refresh, event writes, conflicts.

Vaght keeps no calendar tokens: Google goes through Core's integrations hub (Token Vault) as the
host's own personal connection. Microsoft and CalDAV are not in Core's hub yet (see
``docs/integration-requests.md``): they stay behind settings that are off. ``fake`` is an in-process
CalDAV stand-in so the whole sync can be run and tested without any account.

What is read is free/busy only: start and end. A title, a description or an attendee of someone
else's event is never requested, never parsed and never stored (spec §10.1).
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.db import SessionMaker, system_session
from vaght_api.domain.meetings import checked_link
from vaght_api.domain.tz import MIN, Interval, merge, subtract
from vaght_api.errors import Problem
from vaght_api.ids import new_id
from vaght_api.models.booking import Booking
from vaght_api.models.hosting import (
    BusyInterval,
    CalendarLink,
    CalendarWrite,
    Host,
    Notice,
    TestCalendarEvent,
)
from vaght_api.platform import Platform
from vaght_api.settings import Settings

log = structlog.get_logger()

HUB_PROVIDERS = {"resana", "google"}
FAILURES_BEFORE_OPEN = 3  # the circuit breaker of a provider/connection opens after these
RETRY_FOR = timedelta(hours=24)
DELAYS = (30, 60, 120, 300, 600, 1200, 1800, 3600)  # seconds; then hourly until 24 hours


class ProviderDown(Exception):  # noqa: N818
    """The provider cannot be reached or refused; the caller applies the stale-calendar policy."""


class NotConnected(Exception):  # noqa: N818
    """The person has no usable connection (revoked in Core, never finished)."""


@dataclass(frozen=True, slots=True)
class WriteResult:
    event_id: str
    meet_url: str | None = None


def provider_enabled(settings: Settings, provider: str) -> bool:
    return {
        "resana": settings.resana_calendar,
        "google": settings.google_calendar and settings.platform_mode == "http",
        "microsoft": settings.microsoft_calendar,
        "caldav": settings.caldav_calendar,
        "fake": settings.test_calendar,
        "internal": True,
    }.get(provider, False)


async def zoom_available(platform: Platform, settings: Settings, host: Host | None) -> bool:
    if host is None or not settings.zoom_managed_enabled or settings.platform_mode != "http":
        return False
    try:
        result = await platform.hub_action(
            org_id=host.tenant_id,
            provider="zoom",
            action="availability",
            arguments={},
            user_id=host.user_id,
        )
    except Problem:
        return False
    return result is not None and result.get("enabled") is True


async def zoom_request(
    platform: Platform, booking: Booking, host: Host, *, cancel: bool, meeting_id: str | None
) -> WriteResult | None:
    """Send only the host identity, stable request key and schedule to Core."""
    key = f"vaght-zoom-{booking.id}"
    args: dict[str, Any] = {"request_id": key}
    if cancel:
        if meeting_id:
            args["meeting_id"] = meeting_id
    else:
        args.update(
            start=booking.start_at.astimezone(UTC).isoformat(),
            end=booking.end_at.astimezone(UTC).isoformat(),
        )
    try:
        result = await platform.hub_action(
            org_id=host.tenant_id,
            provider="zoom",
            action="cancel_meeting" if cancel else "create_meeting",
            arguments=args,
            user_id=host.user_id,
            idempotency_key=f"del-{key}" if cancel else key,
        )
        if not result:
            raise ProviderDown("Zoom unavailable")
        if cancel:
            if result.get("cancelled") is not True:
                raise ProviderDown("Zoom cancellation unconfirmed")
            return None
        identifier = result.get("meeting_id")
        url = checked_link("zoom", result.get("join_url"))
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(r"[0-9]{9,11}", identifier)
            or url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1] != identifier
        ):
            raise ProviderDown("Invalid Zoom meeting")
        return WriteResult(identifier, url)
    except Problem:
        raise ProviderDown("Zoom unavailable") from None


class CalendarGateway:
    """One place that talks to calendar providers; tests replace it with a scripted double."""

    def __init__(self, platform: Platform, settings: Settings, sessionmaker: SessionMaker) -> None:
        self._platform = platform
        self._settings = settings
        self._sessionmaker = sessionmaker

    async def free_busy(
        self,
        link: CalendarLink,
        host: Host,
        start: datetime,
        end: datetime,
        *,
        timeout: float | None = None,
    ) -> list[Interval]:
        if not provider_enabled(self._settings, link.provider):
            raise ProviderDown(f"{link.provider} is not enabled")
        if link.provider == "internal":
            return []
        if link.provider == "fake":
            return await self._fake_busy(link, start, end)
        try:
            result = await self._platform.hub_action(
                org_id=link.tenant_id,
                provider=link.provider,
                action="free_busy",
                arguments={
                    "start": start.astimezone(UTC).isoformat(),
                    "end": end.astimezone(UTC).isoformat(),
                    "calendars": [link.calendar_ref],
                    "time_zone": "UTC",
                },
                user_id=host.user_id,
                connection_id=link.connection_id,
                timeout=timeout,
            )
        except Problem as exc:
            raise ProviderDown(exc.slug) from exc
        if result is None:
            raise NotConnected(link.provider)
        out: list[Interval] = []
        try:
            # A malformed / partial response must not silently clear an existing busy cache.
            calendars = result["calendars"]
            entries = [calendars["primary"]] if link.provider == "google" else calendars.values()
            for entry in entries:
                if entry.get("errors") or not isinstance(entry.get("busy"), list):
                    raise ProviderDown("calendar query failed")
                for item in entry["busy"]:
                    lo = datetime.fromisoformat(item["start"])
                    hi = datetime.fromisoformat(item["end"])
                    if lo.tzinfo is None or hi.tzinfo is None or hi <= lo:
                        raise ProviderDown("invalid calendar interval")
                    out.append(Interval(lo.astimezone(UTC), hi.astimezone(UTC)))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ProviderDown("invalid calendar response") from exc
        return merge(out)

    async def write_event(
        self,
        link: CalendarLink,
        host: Host,
        *,
        key: str,
        summary: str,
        start: datetime,
        end: datetime,
        location: str,
        description: str,
        attendees: list[str],
        meet: bool,
    ) -> WriteResult:
        if not provider_enabled(self._settings, link.provider):
            raise ProviderDown(f"{link.provider} is not enabled")
        if link.provider == "fake":
            return await self._fake_write(link, key, summary, start, end)
        if link.provider == "internal":
            return WriteResult(f"internal:{key}")
        if link.provider == "google" and (link.scope_level != "events" or not link.write_target):
            raise NotConnected("Google event access is unavailable")
        try:
            result = await self._platform.hub_action(
                org_id=link.tenant_id,
                provider=link.provider,
                action="create_event",
                arguments={
                    "summary": summary,
                    "description": description,
                    "start": start.astimezone(UTC).isoformat(),
                    "end": end.astimezone(UTC).isoformat(),
                    "time_zone": "UTC",
                    "attendees": attendees,
                    "location": location,
                    "meet": meet,
                    "calendar_id": link.calendar_ref,
                    "request_id": key,
                },
                user_id=host.user_id,
                connection_id=link.connection_id,
                idempotency_key=key,
            )
        except Problem as exc:
            raise ProviderDown(exc.slug) from exc
        if result is None:
            raise NotConnected(link.provider)
        if link.provider == "google":
            event_id = result.get("event_id")
            if not isinstance(event_id, str) or not 1 <= len(event_id) <= 200:
                raise ProviderDown("missing Google event reference")
            url = result.get("meet_link")
            if meet and (
                not isinstance(url, str)
                or not re.fullmatch(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}", url)
            ):
                # Core deduplicates retries with the original creation key.
                raise ProviderDown("Google Meet link is not ready")
            return WriteResult(event_id, url if meet else None)
        return WriteResult(str(result.get("event_id") or key), result.get("meet_link"))

    async def delete_event(
        self, link: CalendarLink, host: Host, event_id: str | None, *, key: str
    ) -> None:
        if not provider_enabled(self._settings, link.provider):
            raise ProviderDown(f"{link.provider} is not enabled")
        if not event_id and link.provider != "google":
            raise ProviderDown("Missing calendar event ID")
        if link.provider == "fake":
            async with system_session(self._sessionmaker) as session:
                await session.execute(
                    delete(TestCalendarEvent).where(TestCalendarEvent.id == event_id)
                )
            return
        if link.provider == "internal":
            return
        try:
            result = await self._platform.hub_action(
                org_id=link.tenant_id,
                provider=link.provider,
                action="cancel_event",
                arguments={
                    **({"event_id": event_id} if event_id else {"request_id": key}),
                    "calendar_id": link.calendar_ref,
                },
                user_id=host.user_id,
                connection_id=link.connection_id,
                idempotency_key=f"del-{key}",
            )
        except Problem as exc:
            raise ProviderDown(exc.slug) from exc
        if result is None:
            raise NotConnected(link.provider)

    # --- the in-process CalDAV stand-in --------------------------------------------------------
    async def _fake_busy(
        self, link: CalendarLink, start: datetime, end: datetime
    ) -> list[Interval]:
        async with system_session(self._sessionmaker) as session:
            rows = (
                await session.scalars(
                    select(TestCalendarEvent.during).where(
                        TestCalendarEvent.calendar_link_id == link.id,
                        TestCalendarEvent.during.overlaps(Range(start, end)),
                    )
                )
            ).all()
        return merge(Interval(r.lower.astimezone(UTC), r.upper.astimezone(UTC)) for r in rows)

    async def _fake_write(
        self, link: CalendarLink, key: str, summary: str, start: datetime, end: datetime
    ) -> WriteResult:
        event_id = f"tst_{key[-24:]}"
        async with system_session(self._sessionmaker) as session:
            existing = await session.get(TestCalendarEvent, event_id)
            if existing is None:
                session.add(
                    TestCalendarEvent(
                        id=event_id,
                        tenant_id=link.tenant_id,
                        calendar_link_id=link.id,
                        during=Range(start, end),
                        summary=summary,
                        created_by="vaght",
                    )
                )
        return WriteResult(event_id, None)


# --- busy cache -----------------------------------------------------------------------------


def next_poll(settings: Settings, active: bool, now: datetime) -> datetime:
    seconds = settings.busy_poll_active_seconds if active else settings.busy_poll_idle_seconds
    return now + timedelta(seconds=seconds)


async def refresh_busy(
    session: AsyncSession,
    gateway: CalendarGateway,
    settings: Settings,
    link: CalendarLink,
    host: Host,
    *,
    now: datetime | None = None,
    active: bool = True,
) -> int:
    """Replace the cached busy periods of one calendar with what the provider says now.

    Returns how many periods were stored. Failures count towards the circuit breaker; after
    ``FAILURES_BEFORE_OPEN`` in a row the host gets one alert (not one per poll)."""
    now = now or clock.now()
    horizon = now + timedelta(days=settings.busy_horizon_days)
    try:
        busy = await gateway.free_busy(link, host, now - timedelta(hours=1), horizon)
    except NotConnected:
        await mark_revoked(session, link, "connection_missing")
        return 0
    except ProviderDown as exc:
        link.failures += 1
        link.last_error = str(exc)[:300]
        if link.failures >= FAILURES_BEFORE_OPEN and link.status != "pending":
            link.status = "error"
            link.error_since = link.error_since or now
            await open_notice(
                session,
                link.tenant_id,
                host.id,
                "calendar_down",
                link.id,
                {"calendar_link_id": link.id},
            )
        link.next_poll_at = now + timedelta(seconds=min(60 * 2**link.failures, 3600))
        return 0
    await session.execute(delete(BusyInterval).where(BusyInterval.calendar_link_id == link.id))
    for span in busy:
        session.add(
            BusyInterval(
                tenant_id=link.tenant_id,
                calendar_link_id=link.id,
                during=Range(span.start, span.end),
                fetched_at=now,
            )
        )
    link.status = "active"
    link.failures = 0
    link.last_error = None
    link.error_since = None
    link.last_synced_at = now
    link.next_poll_at = next_poll(settings, active, now)
    await close_notice(session, host.id, "calendar_down", link.id)
    return len(busy)


async def mark_revoked(session: AsyncSession, link: CalendarLink, reason: str) -> None:
    """The connection was revoked in Core: stop syncing, drop its busy cache, tell the host.
    Bookings stay; they remain in the ICS feed (spec §3 "قطع اتصال")."""
    link.status = "revoked"
    link.revoked_at = clock.now()
    link.last_error = reason
    link.write_target = False
    link.pending_write_target = False
    await session.execute(delete(BusyInterval).where(BusyInterval.calendar_link_id == link.id))
    await open_notice(
        session,
        link.tenant_id,
        link.host_id,
        "calendar_revoked",
        link.id,
        {"calendar_link_id": link.id},
    )


async def open_notice(
    session: AsyncSession,
    tenant_id: str,
    host_id: str,
    kind: str,
    subject_id: str | None,
    data: dict[str, Any],
    severity: str = "warning",
) -> bool:
    """One open alert per (host, kind, subject); returns True if this call opened it."""
    existing = await session.scalar(
        select(Notice.id).where(
            Notice.host_id == host_id,
            Notice.kind == kind,
            Notice.subject_id == subject_id,
            Notice.resolved_at.is_(None),
        )
    )
    if existing:
        return False
    session.add(
        Notice(
            id=new_id("ntc"),
            tenant_id=tenant_id,
            host_id=host_id,
            kind=kind,
            severity=severity,
            subject_id=subject_id,
            data=data,
            created_at=clock.now(),
        )
    )
    return True


async def close_notice(
    session: AsyncSession, host_id: str, kind: str, subject_id: str | None
) -> None:
    await session.execute(
        text(
            "UPDATE notices SET resolved_at = now() WHERE host_id = :h AND kind = :k "
            "AND subject_id IS NOT DISTINCT FROM :s AND resolved_at IS NULL"
        ),
        {"h": host_id, "k": kind, "s": subject_id},
    )


# --- conflicts after a booking ------------------------------------------------------------------

BOOKING_TOLERANCE = timedelta(seconds=60)


async def detect_conflicts(session: AsyncSession, link: CalendarLink, host: Host) -> list[str]:
    """Bookings of this host that a *new* external busy period now overlaps (spec §3 "تداخل پس
    از رزرو"). The event Vaght wrote itself is not a conflict. Returns the booking ids alerted."""
    now = clock.now()
    rows = (
        await session.execute(
            select(BusyInterval.during).where(BusyInterval.calendar_link_id == link.id)
        )
    ).all()
    busy = [Interval(r[0].lower.astimezone(UTC), r[0].upper.astimezone(UTC)) for r in rows]
    if not busy:
        return []
    bookings = (
        await session.scalars(
            select(Booking).where(
                Booking.host_ids.contains([host.id]),
                Booking.status.in_(("confirmed", "pending_approval")),
                Booking.end_at > now,
            )
        )
    ).all()
    # the events Vaght wrote itself are busy time too (and neighbours merge into one period), so
    # they are taken out of the busy time before looking for anything foreign; a sliver shorter
    # than the tolerance is the clock difference of the provider, not a meeting
    own = [
        Interval(b.start_at - BOOKING_TOLERANCE, b.end_at + BOOKING_TOLERANCE)
        for b in bookings
        if b.calendar_write == "ok"
    ]
    foreign = [i for i in subtract(busy, own) if i.minutes > BOOKING_TOLERANCE.total_seconds() / 60]
    alerted: list[str] = []
    for booking in bookings:
        mine = Interval(booking.start_at, booking.end_at)
        hits = [b for b in foreign if b.overlaps(mine)]
        if hits and not booking.conflict_noticed:
            booking.conflict_noticed = True
            if await open_notice(
                session,
                booking.tenant_id,
                host.id,
                "conflict",
                booking.id,
                {"booking_id": booking.id, "calendar_link_id": link.id},
                "warning",
            ):
                alerted.append(booking.id)
        elif not hits and booking.conflict_noticed:
            booking.conflict_noticed = False
            await close_notice(session, host.id, "conflict", booking.id)
    return alerted


# --- writing events -------------------------------------------------------------------------


async def queue_write(
    session: AsyncSession, booking: Booking, host: Host, link: CalendarLink, action: str
) -> CalendarWrite:
    now = clock.now()
    write = CalendarWrite(
        id=new_id("cwr"),
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        host_id=host.id,
        calendar_link_id=link.id,
        action=action,
        next_attempt_at=now,
        give_up_at=now + RETRY_FOR,
        external_event_id=booking.external_event_ids.get(link.id),
    )
    session.add(write)
    if action != "delete":
        booking.calendar_write = "pending"
    return write


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=DELAYS[attempts] if attempts < len(DELAYS) else 3600)


def event_summary(event_title: str, guest_name: str | None) -> str:
    """«{نوع جلسه} — {نام مهمان}»: the title of the event Vaght creates."""
    return f"{event_title} — {guest_name or 'مهمان'}"[:300]


_ = MIN
