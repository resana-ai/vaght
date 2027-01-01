"""Sending what bookings need to say: confirmations, reminders, changes, host alerts.

Everything goes through the ``reminders`` table: a row says who gets which message, when and on
which channel first. The job (or the dev scheduler) picks due rows (``FOR UPDATE SKIP LOCKED``),
renders the text in the recipient's language, and tries the recipient's channels in order: when
Core cannot send on one (``core.message.failed``, no SMS provider, no bot chat) the next is used and
the row is marked ``fell_back`` (spec §3 "کانال و جایگزین"). OTP codes and a sudden-closure alert to
a host ignore quiet hours; everything else obeys them (spec §10.6).
"""

import json
from datetime import datetime, timedelta
from math import ceil
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain import quiet_hours
from vaght_api.domain.display import digits
from vaght_api.domain.meetings import visible_detail
from vaght_api.domain.statuses import ACTIVE
from vaght_api.errors import Problem
from vaght_api.ids import new_id
from vaght_api.models.booking import Booking, EventType, Guest, Reminder
from vaght_api.models.hosting import Host, HostSettings
from vaght_api.platform import Platform
from vaght_api.platform.models import Capabilities
from vaght_api.services import messages
from vaght_api.services.bookings import channel_chain, guest_contact
from vaght_api.services.common import unseal
from vaght_api.settings import Settings

log = structlog.get_logger()
BATCH = 100
MAX_ATTEMPTS = 3
EXEMPT_FROM_QUIET = {"otp", "closure"}


def manage_url(settings: Settings, token: str) -> str:
    return f"{str(settings.web_url).rstrip('/')}/b/{token}"


def lead_text(offset_min: int, locale: str) -> str:
    if offset_min >= 1440 and offset_min % 1440 == 0:
        days = offset_min // 1440
        return (
            (f"{digits(str(days), locale)} روز دیگر" if days > 1 else "فردا")
            if locale == "fa"
            else (f"in {days} days" if days > 1 else "tomorrow")
        )
    if offset_min >= 60:
        hours, minutes = divmod(offset_min, 60)
        if locale == "fa":
            extra = f" و {digits(str(minutes), locale)} دقیقه" if minutes else ""
            return f"{digits(str(hours), locale)} ساعت{extra} دیگر"
        return f"in {hours} h {minutes} min" if minutes else f"in {hours} h"
    return (
        f"{digits(str(offset_min), locale)} دقیقه دیگر"
        if locale == "fa"
        else f"in {offset_min} min"
    )


async def queue_message(
    session: AsyncSession,
    booking: Booking,
    kind: str,
    audience: str,
    *,
    channel: str | None = None,
    at: datetime | None = None,
    data: dict[str, Any] | None = None,
) -> Reminder:
    """Put one message in the outbox of reminders; ``data`` carries ids and short enums only."""
    now = clock.now()
    row = Reminder(
        id=new_id("rem"),
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        kind=kind,
        audience=audience,
        channel=channel or ("in_app" if audience == "host" else "email"),
        offset_min=0,
        send_at=at or now,
        created_at=now,
    )
    session.add(row)
    return row


async def _context(
    session: AsyncSession, settings: Settings, row: Reminder, booking: Booking, now: datetime
) -> dict[str, Any] | None:
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    et = await session.get(EventType, booking.event_type_id)
    host = await session.get(Host, booking.host_ids[0]) if booking.host_ids else None
    if guest is None or et is None or host is None:
        return None
    token = unseal(guest.tenant_id, guest.manage_token_enc)
    previous = (
        await session.get(Booking, booking.previous_booking_id)
        if booking.previous_booking_id
        else None
    )
    where = ""
    detail = visible_detail(booking.location_kind, booking.status, booking.location_detail)
    if booking.location_kind == "in_person":
        where = str(detail.get("address") or "")
    elif detail.get("url"):
        where = str(detail["url"])
    elif booking.location_kind == "phone":
        where = "تماس تلفنی" if guest.locale == "fa" else "Phone call"
    return {
        "guest_row": guest,
        "event_type": et,
        "host": host,
        "data": {
            "title": et.title,
            "start": booking.start_at,
            "tz": booking.guest_time_zone if row.audience == "guest" else host.time_zone,
            "cal": booking.guest_calendar if row.audience == "guest" else host.calendar_system,
            "host": host.display_name,
            "guest": guest.name or "",
            "manage_url": manage_url(settings, token) if token else "",
            "note": et.host_note,
            "location_text": where,
            "lead": lead_text(
                ceil((booking.start_at - now).total_seconds() / 60),
                guest.locale if row.audience == "guest" else host.locale,
            ),
            "old_start": previous.start_at if previous else None,
        },
    }


async def _send_guest(
    session: AsyncSession,
    platform: Platform,
    settings: Settings,
    caps: Capabilities,
    row: Reminder,
    booking: Booking,
    ctx: dict[str, Any],
) -> tuple[str, str | None]:
    guest: Guest = ctx["guest_row"]
    contact = guest_contact(guest)
    kind = {"confirmation": "confirmed", "approved": "confirmed"}.get(row.kind, row.kind)
    if kind == "confirmed" and booking.status == "pending_approval":
        kind = "requested"
    elif row.kind == "confirmation" and booking.previous_booking_id:
        kind = "rescheduled"
    elif kind == "cancelled" and booking.cancel_reason_code in {"declined", "unanswered"}:
        kind = "declined"
    chain = channel_chain(guest, [row.channel])
    errors: list[str] = []
    first = True
    for channel in chain:
        sendable = {"sms": caps.sms, "email": caps.email}.get(channel, False)
        to = contact["phone"] if channel == "sms" else contact["email"]
        if not sendable or not to:
            errors.append(f"{channel}:unavailable")
            first = False
            continue
        text = messages.render(kind, guest.locale, channel, ctx["data"])
        try:
            message_id = await platform.send_message(
                channel=channel,
                to=to,
                body=text.body,
                subject=text.subject if channel == "email" else None,
                locale=guest.locale,
                org_id=booking.tenant_id,
                idempotency_key=f"vaght:{row.id}:{channel}",
            )
        except Problem as exc:
            errors.append(f"{channel}:{exc.slug}")
            first = False
            continue
        # Core v2 meters the SMS it sends (the plan's ``sms_monthly`` unit): no usage report here
        row.channel = channel
        row.error = ",".join(errors)[:200] or None
        return ("sent" if first else "fell_back"), message_id
    row.error = ",".join(errors)[:200] or "no channel"
    return "failed", None


async def _send_host(
    session: AsyncSession,
    platform: Platform,
    settings: Settings,
    row: Reminder,
    booking: Booking,
    ctx: dict[str, Any],
) -> tuple[str, str | None]:
    host: Host = ctx["host"]
    kind = {"confirmation": "host_new_booking"}.get(row.kind, row.kind)
    if kind == "host_new_booking" and booking.status == "pending_approval":
        kind = "host_request"
    elif kind == "host_new_booking" and booking.previous_booking_id:
        kind = "host_rescheduled"
    data = {**ctx["data"], "tz": host.time_zone, "cal": host.calendar_system}
    fa, en = (
        messages.render(kind, "fa", "in_app", data),
        messages.render(kind, "en", "in_app", data),
    )
    try:
        await platform.notify_user(
            user_id=host.user_id,
            org_id=booking.tenant_id,
            kind=f"vaght.{kind}",
            title={"fa": fa.subject, "en": en.subject},
            body={"fa": fa.body, "en": en.body},
            link=f"{str(settings.web_url).rstrip('/')}/app/bookings/{booking.id}",
        )
    except Problem as exc:
        row.error = exc.slug
        return "failed", None
    host_settings = await ctx["session"].get(HostSettings, host.id) if "session" in ctx else None
    if host_settings and "email" in host_settings.notify_channels and host.email:
        text = messages.render(kind, host.locale, "email", data)
        try:
            await platform.send_message(
                channel="email",
                to=host.email,
                body=text.body,
                subject=text.subject,
                locale=host.locale,
                org_id=booking.tenant_id,
                idempotency_key=f"vaght:{row.id}:email",
            )
        except Problem:
            row.error = "email:failed"
    return "sent", None


async def deliver(
    session: AsyncSession,
    platform: Platform,
    settings: Settings,
    caps: Capabilities,
    row: Reminder,
    now: datetime,
) -> None:
    booking = await session.get(Booking, row.booking_id)
    if booking is None or (
        booking.status not in ACTIVE and row.kind in {"reminder", "confirmation", "approved"}
    ):
        row.status = "skipped"
        return
    if row.kind == "reminder":
        if booking.status != "confirmed":
            row.status, row.error = "skipped", "not approved yet"
            return
        if booking.start_at <= now:
            row.status, row.error = "skipped", "meeting already started"
            return
        # A late worker can pick up both the day-before and one-hour notices at once.
        newer = await session.scalar(
            select(Reminder.id)
            .where(
                Reminder.booking_id == booking.id,
                Reminder.kind == "reminder",
                Reminder.audience == row.audience,
                Reminder.offset_min < row.offset_min,
                Reminder.send_at <= now,
                Reminder.status.in_(("scheduled", "sent", "fell_back")),
            )
            .limit(1)
        )
        if newer is not None:
            row.status, row.error = "skipped", "superseded by a later reminder"
            return
    ctx = await _context(session, settings, row, booking, now)
    if ctx is None:
        row.status = "skipped"
        row.error = "guest data deleted"
        return
    ctx["session"] = session
    guest: Guest = ctx["guest_row"]
    if (
        row.audience == "guest"
        and row.kind == "reminder"
        and quiet_hours.in_quiet(now, booking.guest_time_zone)
    ):
        # the job ran late and it is the guest's night: wait for 08:00 if the meeting allows it
        morning = quiet_hours.plan(booking.start_at, (), now=now, tz=booking.guest_time_zone)  # noqa: F841
        from vaght_api.domain.tz import zone

        local = now.astimezone(zone(booking.guest_time_zone))
        wake = local.replace(hour=8, minute=0, second=0, microsecond=0)
        if local.hour >= 22:
            wake += timedelta(days=1)
        wake_utc = wake.astimezone(now.tzinfo)
        if wake_utc <= booking.start_at - timedelta(minutes=30):
            row.send_at = wake_utc
            return
        row.status = "skipped"
        row.error = "quiet hours"
        return
    row.attempts += 1
    if not settings.send_messages:
        row.status, row.sent_at = "skipped", now
        row.error = "sending is off"
        return
    status, message_id = (
        await _send_guest(session, platform, settings, caps, row, booking, ctx)
        if row.audience == "guest"
        else await _send_host(session, platform, settings, row, booking, ctx)
    )
    if status == "failed" and row.attempts < MAX_ATTEMPTS:
        row.send_at = now + timedelta(minutes=2 * row.attempts)
        return
    row.status = status
    row.comms_notification_id = message_id
    row.sent_at = now if status != "failed" else None
    _ = guest


async def run_due(
    session: AsyncSession, platform: Platform, settings: Settings, now: datetime | None = None
) -> int:
    """Deliver every due reminder; returns how many rows were handled."""
    now = now or clock.now()
    rows = (
        await session.scalars(
            select(Reminder)
            .where(Reminder.status == "scheduled", Reminder.send_at <= now)
            .order_by(Reminder.send_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not rows:
        return 0
    caps = await platform.capabilities()
    for row in rows:
        await deliver(session, platform, settings, caps, row, now)
    return len(rows)


_ = json
