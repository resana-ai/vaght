from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import random_token, token_hash
from resana_core.errors import invalid, not_found
from resana_core.i18n import Translator
from resana_core.kit.ids import new_id
from resana_core.models import Availability, CalendarEvent, Org, User
from resana_core.providers.mail import Attachment
from resana_core.runtime import Runtime
from resana_core.services import comms
from resana_core.templating import EmailContent

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_WEEK = {
    "sat": [["09:00", "17:00"]],
    "sun": [["09:00", "17:00"]],
    "mon": [["09:00", "17:00"]],
    "tue": [["09:00", "17:00"]],
    "wed": [["09:00", "17:00"]],
    "thu": [],
    "fri": [],
}


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    raw = line.encode()
    if len(raw) <= 74:
        return line
    parts: list[str] = []
    current = b""
    for char in line:
        encoded = char.encode()
        if len(current) + len(encoded) > 73:
            parts.append(current.decode())
            current = b""
        current += encoded
    parts.append(current.decode())
    return "\r\n ".join(parts)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def ics_document(
    event: CalendarEvent,
    *,
    method: str,
    organizer: tuple[str, str] | None,
    attendees: list[tuple[str, str]],
    domain: str,
) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//Resana//Platform Calendar//EN",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{event.uid}",
        f"SEQUENCE:{event.sequence}",
        f"DTSTAMP:{_stamp(datetime.now(UTC))}",
        f"DTSTART:{_stamp(event.starts_at)}",
        f"DTEND:{_stamp(event.ends_at)}",
        f"SUMMARY:{_escape(event.title)}",
        f"STATUS:{'CANCELLED' if event.status == 'cancelled' else 'CONFIRMED'}",
        "TRANSP:OPAQUE",
    ]
    if event.description:
        lines.append(f"DESCRIPTION:{_escape(event.description)}")
    where = event.meeting_url or event.location
    if where:
        lines.append(f"LOCATION:{_escape(where)}")
    if event.meeting_url:
        lines.append(f"URL:{event.meeting_url}")
    if organizer:
        lines.append(f"ORGANIZER;CN={_escape(organizer[1])}:mailto:{organizer[0]}")
    else:
        lines.append(f"ORGANIZER;CN=Resana:mailto:calendar@{domain}")
    lines.extend(
        f"ATTENDEE;CN={_escape(name)};ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=FALSE:mailto:{email}"
        for email, name in attendees
    )
    lines += [
        "BEGIN:VALARM",
        "TRIGGER:-PT15M",
        "ACTION:DISPLAY",
        "DESCRIPTION:Reminder",
        "END:VALARM",
    ]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def feed_document(events: list[CalendarEvent], *, name: str) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//Resana//Platform Calendar//EN",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(name)}",
        "X-PUBLISHED-TTL:PT15M",
    ]
    for event in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{event.uid}",
            f"SEQUENCE:{event.sequence}",
            f"DTSTAMP:{_stamp(event.updated_at or event.created_at)}",
            f"DTSTART:{_stamp(event.starts_at)}",
            f"DTEND:{_stamp(event.ends_at)}",
            f"SUMMARY:{_escape(event.title)}",
            f"STATUS:{'CANCELLED' if event.status == 'cancelled' else 'CONFIRMED'}",
        ]
        if event.meeting_url or event.location:
            lines.append(f"LOCATION:{_escape(event.meeting_url or event.location or '')}")
        if event.description:
            lines.append(f"DESCRIPTION:{_escape(event.description)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def _parse_time(value: Any, field: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise invalid(f"{field} must be an ISO 8601 date-time", field=field) from exc
    if moment.tzinfo is None:
        raise invalid(f"{field} needs a time zone offset", field=field)
    return moment


async def _invite(session: AsyncSession, rt: Runtime, event: CalendarEvent, *, method: str) -> None:
    users = (await session.scalars(select(User).where(User.id.in_(event.attendee_user_ids)))).all()
    organizer = (
        await session.get(User, event.organizer_user_id) if event.organizer_user_id else None
    )
    attendees = [(u.email, u.name) for u in users] + [
        (str(a["email"]), str(a.get("name") or a["email"]))
        for a in event.external_attendees
        if a.get("email")
    ]
    ics = ics_document(
        event,
        method=method,
        organizer=(organizer.email, organizer.name) if organizer else None,
        attendees=attendees,
        domain=rt.settings.inbound_domain,
    ).encode()
    org = await session.get(Org, event.org_id)
    for user in users:
        if user.email_verified_at is None:
            continue
        t = Translator(user.locale)
        when = t.datetime(event.starts_at, user.timezone)
        key = (
            "email.calendar.cancelled"
            if method == "CANCEL"
            else ("email.calendar.updated" if event.sequence > 0 else "email.calendar.invited")
        )
        await comms.send_platform_email(
            session,
            rt,
            to=user.email,
            name=user.name,
            locale=user.locale,
            org_id=event.org_id,
            attachments=[Attachment("invite.ics", "text/calendar", ics, inline_method=method)],
            content=EmailContent(
                subject=t(f"{key}.subject", title=event.title, when=when),
                heading=event.title,
                paragraphs=[
                    t(f"{key}.body", when=when),
                    *(
                        [t("email.calendar.where", where=event.meeting_url or event.location or "")]
                        if (event.meeting_url or event.location)
                        else []
                    ),
                ],
                button=(t("email.calendar.join"), event.meeting_url)
                if event.meeting_url and method != "CANCEL"
                else None,
                footnote=t("email.calendar.footnote"),
                org_name=(org.name_en if user.locale == "en" and org and org.name_en else org.name)
                if org
                else None,
            ),
        )


async def create_event(
    session: AsyncSession, rt: Runtime, *, org_id: str, product: str, body: dict[str, Any]
) -> CalendarEvent:
    starts = _parse_time(body.get("start") or body.get("starts_at"), "start")
    ends = _parse_time(body.get("end") or body.get("ends_at"), "end")
    if ends <= starts:
        raise invalid("the event must end after it starts", field="end")
    if (ends - starts) > timedelta(hours=12):
        raise invalid("events cannot be longer than 12 hours", field="end")
    source_ref = str(body.get("source_ref") or body.get("ref") or "") or None
    if source_ref:
        existing = await session.scalar(
            select(CalendarEvent).where(
                CalendarEvent.org_id == org_id,
                CalendarEvent.source_ref == source_ref,
                CalendarEvent.status != "cancelled",
            )
        )
        if existing is not None:
            return await update_event(session, rt, existing, body)
    location = str(body.get("location") or "") or None
    meeting = str(body.get("meeting_url") or "") or None
    if location and location.startswith(("https://", "http://")) and not meeting:
        meeting, location = location, None
    event = CalendarEvent(
        id=new_id("cal"),
        org_id=org_id,
        product=product,
        uid=f"{new_id('cal')}@{rt.settings.inbound_domain}",
        sequence=0,
        organizer_user_id=body.get("organizer_user_id"),
        title=str(body.get("title") or "")[:300] or "Meeting",
        description=str(body.get("description") or "") or None,
        location=location,
        meeting_url=meeting,
        starts_at=starts,
        ends_at=ends,
        timezone=str(body.get("timezone") or "Asia/Tehran"),
        attendee_user_ids=[str(u) for u in body.get("attendee_user_ids") or []],
        external_attendees=[a for a in body.get("external_attendees") or [] if isinstance(a, dict)],
        status="confirmed",
        source_ref=source_ref,
    )
    session.add(event)
    await session.flush()
    if body.get("send_invites", True):
        await _invite(session, rt, event, method="REQUEST")
    await outbox.emit(
        session,
        "core.calendar.changed",
        key=event.id,
        org_id=org_id,
        data={"event_id": event.id, "product": product, "change": "created"},
    )
    return event


async def update_event(
    session: AsyncSession, rt: Runtime, event: CalendarEvent, body: dict[str, Any]
) -> CalendarEvent:
    if "start" in body or "starts_at" in body:
        event.starts_at = _parse_time(body.get("start") or body.get("starts_at"), "start")
    if "end" in body or "ends_at" in body:
        event.ends_at = _parse_time(body.get("end") or body.get("ends_at"), "end")
    if event.ends_at <= event.starts_at:
        raise invalid("the event must end after it starts", field="end")
    for key in ("title", "description", "location", "meeting_url"):
        if key in body:
            setattr(event, key, str(body[key] or "") or None)
    if "attendee_user_ids" in body:
        event.attendee_user_ids = [str(u) for u in body["attendee_user_ids"] or []]
    event.sequence += 1
    event.status = "confirmed"
    await session.flush()
    if body.get("send_invites", True):
        await _invite(session, rt, event, method="REQUEST")
    await outbox.emit(
        session,
        "core.calendar.changed",
        key=event.id,
        org_id=event.org_id,
        data={"event_id": event.id, "product": event.product, "change": "updated"},
    )
    return event


async def cancel_event(
    session: AsyncSession, rt: Runtime, *, org_id: str, event_id: str, product: str | None = None
) -> None:
    """Cancel an event of the org; with ``product``, only one that product made."""
    event = await session.get(CalendarEvent, event_id)
    if event is None or event.org_id != org_id or (product and event.product != product):
        raise not_found("event")
    if event.status == "cancelled":
        return
    event.status = "cancelled"
    event.sequence += 1
    await session.flush()
    await _invite(session, rt, event, method="CANCEL")
    await outbox.emit(
        session,
        "core.calendar.changed",
        key=event.id,
        org_id=org_id,
        data={"event_id": event.id, "product": event.product, "change": "cancelled"},
    )


def _off_hours(
    availability: Availability | None, start: datetime, end: datetime
) -> list[dict[str, str]]:
    if availability is None:
        return []
    tz = ZoneInfo(availability.timezone or "Asia/Tehran")
    weekly = availability.weekly or DEFAULT_WEEK
    out: list[dict[str, str]] = []
    day: date = start.astimezone(tz).date()
    last: date = end.astimezone(tz).date()
    while day <= last:
        windows = sorted(
            (time.fromisoformat(a), time.fromisoformat(b))
            for a, b in weekly.get(WEEKDAYS[day.weekday()], [])
        )
        cursor = datetime.combine(day, time(0, 0), tz)
        for open_at, close_at in windows:
            opening = datetime.combine(day, open_at, tz)
            if opening > cursor:
                out.append(
                    {
                        "start": cursor.astimezone(UTC).isoformat(),
                        "end": opening.astimezone(UTC).isoformat(),
                        "kind": "off_hours",
                    }
                )
            cursor = max(cursor, datetime.combine(day, close_at, tz))
        midnight = datetime.combine(day + timedelta(days=1), time(0, 0), tz)
        if cursor < midnight:
            out.append(
                {
                    "start": cursor.astimezone(UTC).isoformat(),
                    "end": midnight.astimezone(UTC).isoformat(),
                    "kind": "off_hours",
                }
            )
        day += timedelta(days=1)
    out.extend(
        {"start": block["start"], "end": block["end"], "kind": "time_off"}
        for block in availability.time_off or []
    )
    return out


async def free_busy(
    session: AsyncSession,
    *,
    org_id: str,
    user_ids: list[str],
    start: datetime,
    end: datetime,
    include_off_hours: bool,
) -> dict[str, list[dict[str, str]]]:
    if end <= start or end - start > timedelta(days=62):
        raise invalid("the window must be positive and at most 62 days")
    events = (
        await session.scalars(
            select(CalendarEvent).where(
                CalendarEvent.status != "cancelled",
                CalendarEvent.starts_at < end,
                CalendarEvent.ends_at > start,
            )
        )
    ).all()
    availability = {
        a.user_id: a
        for a in (
            await session.scalars(select(Availability).where(Availability.user_id.in_(user_ids)))
        ).all()
    }
    out: dict[str, list[dict[str, str]]] = {}
    for user_id in user_ids:
        busy = [
            {
                "start": e.starts_at.astimezone(UTC).isoformat(),
                "end": e.ends_at.astimezone(UTC).isoformat(),
                "kind": "event",
            }
            for e in events
            if user_id in e.attendee_user_ids or e.organizer_user_id == user_id
        ]
        if include_off_hours:
            busy += _off_hours(availability.get(user_id), start, end)
        else:
            busy += [
                {"start": b["start"], "end": b["end"], "kind": "time_off"}
                for b in (availability[user_id].time_off if user_id in availability else [])
            ]
        out[user_id] = sorted(busy, key=lambda b: b["start"])
    return out


async def availability_of(session: AsyncSession, user: User) -> Availability:
    row = await session.get(Availability, user.id)
    if row is None:
        row = Availability(
            user_id=user.id,
            timezone=user.timezone,
            weekly=dict(DEFAULT_WEEK),
            time_off=[],
            updated_at=datetime.now(UTC),
        )
        session.add(row)
        await session.flush()
    return row


async def set_availability(
    session: AsyncSession,
    user: User,
    *,
    weekly: dict[str, list[list[str]]],
    time_off: list[dict[str, str]],
    timezone: str,
) -> Availability:
    for day, windows in weekly.items():
        if day not in WEEKDAYS:
            raise invalid(f"unknown weekday {day}")
        for window in windows:
            if len(window) != 2 or time.fromisoformat(window[0]) >= time.fromisoformat(window[1]):
                raise invalid(f"invalid working hours on {day}")
    cleaned_off = []
    for block in time_off:
        start, end = _parse_time(block.get("start"), "start"), _parse_time(block.get("end"), "end")
        if end <= start:
            raise invalid("time off must end after it starts")
        cleaned_off.append(
            {
                "start": start.astimezone(UTC).isoformat(),
                "end": end.astimezone(UTC).isoformat(),
                "note": str(block.get("note") or "")[:120],
            }
        )
    row = await availability_of(session, user)
    row.weekly = weekly
    row.time_off = cleaned_off
    row.timezone = timezone or user.timezone
    row.updated_at = datetime.now(UTC)
    return row


async def rotate_feed(session: AsyncSession, user: User) -> str:
    row = await availability_of(session, user)
    token = random_token(24)
    row.feed_token_hash = token_hash(token)
    return token


async def feed_for_token(
    session: AsyncSession, token: str
) -> tuple[User, list[CalendarEvent]] | None:
    row = await session.scalar(
        select(Availability).where(Availability.feed_token_hash == token_hash(token))
    )
    if row is None:
        return None
    user = await session.get(User, row.user_id)
    if user is None or user.disabled_at is not None:
        return None
    since = datetime.now(UTC) - timedelta(days=30)
    events = (
        await session.scalars(
            select(CalendarEvent)
            .where(CalendarEvent.ends_at > since)
            .order_by(CalendarEvent.starts_at)
        )
    ).all()
    mine = [e for e in events if user.id in e.attendee_user_ids or e.organizer_user_id == user.id]
    return user, mine
