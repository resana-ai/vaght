"""iCalendar (RFC 5545) for booking files, private feeds and public holiday feeds.

A feed carries a booking's title, time, place and the guest's *name* only: never a phone, an
e-mail address or an answer of the booking form (spec §3 "تقویم داخلی و فید ICS").
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

PRODID = "-//Resana AI//Vaght//FA"


def booking_status(status: str) -> str:
    """A request is tentative until a host accepts it. Never confirm an unknown state."""
    if status in {"confirmed", "completed", "no_show"}:
        return "CONFIRMED"
    if status in {"cancelled", "expired", "rescheduled"}:
        return "CANCELLED"
    return "TENTATIVE"


@dataclass(frozen=True, slots=True)
class Entry:
    uid: str
    start: datetime
    end: datetime
    summary: str
    location: str = ""
    description: str = ""
    url: str = ""
    status: str = "CONFIRMED"
    sequence: int = 0
    stamp: datetime | None = None


@dataclass(frozen=True, slots=True)
class AllDay:
    uid: str
    day: date
    summary: str
    description: str = ""


def _escape(text: str) -> str:
    """RFC 5545 TEXT escaping: backslash, semicolon, comma and newlines."""
    table = {"\\": "\\\\", ";": "\\;", ",": "\\,", "\r": "", "\n": "\\n"}
    return "".join(table.get(ch, ch) for ch in text)


def _fold(line: str) -> str:
    """Lines are at most 75 octets; continuation lines start with one space."""
    raw = line.encode()
    if len(raw) <= 75:
        return line
    out: list[str] = []
    current = b""
    for ch in line:
        piece = ch.encode()
        if len(current) + len(piece) > (75 if not out else 74):
            out.append(current.decode())
            current = piece
        else:
            current += piece
    out.append(current.decode())
    return "\r\n ".join(out)


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def calendar(
    entries: Iterable[Entry] = (),
    *,
    name: str,
    all_day: Iterable[AllDay] = (),
    method: str | None = None,
    now: datetime | None = None,
) -> str:
    stamp = _utc(now or datetime.now(UTC))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_escape(name)}",
    ]
    if method:
        lines.append(f"METHOD:{method}")
    for e in entries:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e.uid}@vaght.resana.ai",
            f"DTSTAMP:{_utc(e.stamp) if e.stamp else stamp}",
            f"DTSTART:{_utc(e.start)}",
            f"DTEND:{_utc(e.end)}",
            f"SUMMARY:{_escape(e.summary)}",
            f"STATUS:{e.status}",
            f"SEQUENCE:{e.sequence}",
        ]
        if e.location:
            lines.append(f"LOCATION:{_escape(e.location)}")
        if e.description:
            lines.append(f"DESCRIPTION:{_escape(e.description)}")
        if e.url:
            lines.append(f"URL:{e.url}")
        lines.append("END:VEVENT")
    for d in all_day:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{d.uid}@vaght.resana.ai",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{d.day:%Y%m%d}",
            f"DTEND;VALUE=DATE:{d.day + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_escape(d.summary)}",
            "TRANSP:TRANSPARENT",
        ]
        if d.description:
            lines.append(f"DESCRIPTION:{_escape(d.description)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
