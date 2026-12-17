"""Reminder schedule and quiet hours (spec §3 "یادآوری و غیبت").

Quiet hours are 22:00–08:00 *of the recipient* (the guest's own zone). A reminder that would land
inside them moves to 21:00 on the evening the quiet period began, so a 07:00 reminder is sent at
21:00 the night before. One-time codes (OTP) and the host's sudden-closure alerts are exempt.
A late booking never gets reminders that are already in the past.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from vaght_api.domain.tz import MIN, zone

QUIET_START = time(22, 0)
QUIET_END = time(8, 0)
EVENING = time(21, 0)
DEFAULT_OFFSETS = (24 * 60, 60)  # minutes before the start
MIN_OFFSET, MAX_OFFSET = 10, 7 * 24 * 60
MAX_REMINDERS = 3


def in_quiet(at: datetime, tz: str, quiet: tuple[time, time] = (QUIET_START, QUIET_END)) -> bool:
    t = at.astimezone(zone(tz)).time()
    start, end = quiet
    return (t >= start or t < end) if start > end else start <= t < end


def evening_before(at: datetime, tz: str) -> datetime:
    """21:00 on the evening on which the quiet period containing ``at`` began."""
    local = at.astimezone(zone(tz))
    day = local.date() if local.time() >= QUIET_START else local.date() - timedelta(days=1)
    return datetime.combine(day, EVENING, tzinfo=zone(tz)).astimezone(at.tzinfo)


@dataclass(frozen=True, slots=True)
class Planned:
    offset_min: int
    send_at: datetime
    moved: bool


def plan(start: datetime, offsets: tuple[int, ...], *, now: datetime, tz: str) -> list[Planned]:
    """When each reminder is sent for a meeting at ``start`` (UTC), for a recipient in ``tz``."""
    out: list[Planned] = []
    for offset in sorted(set(offsets), reverse=True)[:MAX_REMINDERS]:
        if not MIN_OFFSET <= offset <= MAX_OFFSET:
            continue
        desired = start - offset * MIN
        if desired <= now:
            continue  # created late: the moment has passed
        send_at, moved = desired, False
        if in_quiet(desired, tz):
            earlier = evening_before(desired, tz)
            moved = True
            if earlier > now:
                send_at = earlier
            else:  # the evening has gone too: first allowed minute, if it is still before the start
                local = desired.astimezone(zone(tz))
                morning = datetime.combine(local.date(), QUIET_END, tzinfo=zone(tz))
                if local.time() >= QUIET_START:
                    morning += timedelta(days=1)
                morning = morning.astimezone(desired.tzinfo)
                if morning >= start - 30 * MIN:
                    continue
                send_at = max(morning, now)
        if all(p.send_at != send_at for p in out):
            out.append(Planned(offset, send_at, moved))
    return sorted(out, key=lambda p: p.send_at)
