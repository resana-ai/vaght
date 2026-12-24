"""When outreach may be sent: local hours, closed weekdays and official holidays."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.errors import invalid
from resana_core.services import holidays

DEFAULT_HOURS = "09:00-21:00"
FRIDAY = 4


@dataclass(frozen=True, slots=True)
class Window:
    start: time
    end: time
    tz: ZoneInfo
    closed_weekdays: frozenset[int]
    holidays: frozenset[date]

    def is_open(self, at: datetime) -> bool:
        local = at.astimezone(self.tz)
        if local.weekday() in self.closed_weekdays or local.date() in self.holidays:
            return False
        return self.start <= local.time() < self.end

    def next_open(self, at: datetime) -> datetime:
        local = at.astimezone(self.tz)
        for _ in range(60):
            day = local.date()
            if day.weekday() not in self.closed_weekdays and day not in self.holidays:
                if local.time() < self.start:
                    return datetime.combine(day, self.start, self.tz)
                if local.time() < self.end:
                    return local
            local = datetime.combine(day + timedelta(days=1), self.start, self.tz)
        return local


def parse_hours(value: str) -> tuple[time, time]:
    try:
        start, _, end = value.partition("-")
        sh, sm = (int(x) for x in start.strip().split(":"))
        eh, em = (int(x) for x in end.strip().split(":"))
        opens, closes = time(sh, sm), time(eh, em)
    except ValueError as exc:
        raise invalid("hours must look like 09:00-21:00", field="send_window.hours") from exc
    if opens >= closes:
        raise invalid("the send window must open before it closes", field="send_window.hours")
    return opens, closes


def validate(payload: dict[str, Any], default_tz: str) -> dict[str, Any]:
    """Check a send window from an API body and return it normalized."""
    parse_hours(str(payload.get("hours") or DEFAULT_HOURS))
    zone = str(payload.get("time_zone") or default_tz)
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise invalid(f"unknown time zone {zone}", field="send_window.time_zone") from exc
    closed = payload.get("closed_weekdays")
    if closed is not None and not all(isinstance(d, int) and 0 <= d <= 6 for d in closed):
        raise invalid("closed_weekdays are 0 (Monday) to 6", field="send_window.closed_weekdays")
    return dict(payload)


async def holiday_set(session: AsyncSession, around: date, region: str = "IR") -> frozenset[date]:
    days: set[date] = set()
    for year in {around.year, (around + timedelta(days=60)).year}:
        days |= {
            date.fromisoformat(h["date"]) for h in await holidays.compute(session, year, region)
        }
    return frozenset(days)


def from_payload(payload: dict[str, Any], default_tz: str, official: frozenset[date]) -> Window:
    start, end = parse_hours(str(payload.get("hours") or DEFAULT_HOURS))
    closed = payload.get("closed_weekdays")
    if closed is None:
        closed = [FRIDAY] if payload.get("skip_fridays", True) else []
    return Window(
        start=start,
        end=end,
        tz=ZoneInfo(str(payload.get("time_zone") or default_tz)),
        closed_weekdays=frozenset(int(d) for d in closed),
        holidays=official if payload.get("skip_holidays", True) else frozenset(),
    )
