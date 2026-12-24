import hashlib
import json
from datetime import UTC, date, datetime
from typing import Any

from hijridate import Gregorian, Hijri
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.errors import invalid
from resana_core.kit.ids import new_id
from resana_core.kit.jalali import gregorian_to_jalali, jalali_to_gregorian
from resana_core.models import HolidayOverride, HolidayRule, User

RULE_KINDS = {"jalali": "official", "hijri": "religious"}
JALALI_BELOW = 1700


def _hijri_years(year: int) -> range:
    first = Gregorian(year, 1, 1).to_hijri().year
    last = Gregorian(year, 12, 31).to_hijri().year
    return range(first, last + 1)


def _hijri_to_gregorian(hy: int, hm: int, hd: int) -> date | None:
    for day in (hd, 29) if hd == 30 else (hd,):
        try:
            g = Hijri(hy, hm, day).to_gregorian()
        except ValueError, OverflowError:
            continue
        return date(g.year, g.month, g.day)
    return None


async def compute(session: AsyncSession, year: int, region: str = "IR") -> list[dict[str, Any]]:
    rules = (
        await session.scalars(
            select(HolidayRule).where(HolidayRule.region == region, HolidayRule.active.is_(True))
        )
    ).all()
    days: dict[date, dict[str, Any]] = {}
    for rule in rules:
        candidates: list[date] = []
        if rule.calendar == "jalali":
            for jy in (year - 622, year - 621):
                try:
                    candidates.append(jalali_to_gregorian(jy, rule.month, rule.day))
                except ValueError:
                    continue
        elif rule.calendar == "hijri":
            for hy in _hijri_years(year):
                converted = _hijri_to_gregorian(hy, rule.month, rule.day)
                if converted is not None:
                    candidates.append(converted)
        for day in candidates:
            if day.year == year and day not in days:
                days[day] = {
                    "title_fa": rule.title_fa,
                    "title_en": rule.title_en,
                    "source": rule.calendar,
                    "kind": RULE_KINDS.get(rule.calendar, "official"),
                }
    overrides = (
        await session.scalars(
            select(HolidayOverride).where(
                HolidayOverride.region == region,
                HolidayOverride.day >= date(year, 1, 1),
                HolidayOverride.day <= date(year, 12, 31),
            )
        )
    ).all()
    for override in overrides:
        if override.action == "remove":
            days.pop(override.day, None)
        else:
            days[override.day] = {
                "title_fa": override.title_fa,
                "title_en": override.title_en,
                "source": "official",
                "kind": "sudden",
            }
    return [
        {
            "date": day.isoformat(),
            "title": info["title_fa"],
            "title_fa": info["title_fa"],
            "title_en": info["title_en"],
            "jalali": str(gregorian_to_jalali(day)),
            "source": info["source"],
            "kind": info["kind"],
        }
        for day, info in sorted(days.items())
    ]


async def for_year(session: AsyncSession, year: int, region: str = "IR") -> dict[str, Any]:
    """Holidays of a Gregorian year, or of a Jalali year when ``year`` is below 1700
    (Pazira asks for 1405): ``items`` plus ``dates``, the ``calendar`` and a content ``version``."""
    if year < JALALI_BELOW:
        items = [
            item
            for gy in (year + 621, year + 622)
            for item in await compute(session, gy, region)
            if item["jalali"].startswith(f"{year:04d}/")
        ]
        calendar = "jalali"
    else:
        items = await compute(session, year, region)
        calendar = "gregorian"
    digest = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]
    return {
        "items": items,
        "dates": [item["date"] for item in items],
        "region": region,
        "year": year,
        "calendar": calendar,
        "version": f"{region.lower()}-{year}-{digest}",
    }


async def add_override(
    session: AsyncSession,
    *,
    staff: User,
    day: date,
    action: str,
    title_fa: str,
    title_en: str,
    region: str = "IR",
) -> HolidayOverride:
    if action not in ("add", "remove"):
        raise invalid("action must be add or remove")
    override = HolidayOverride(
        id=new_id("hov"),
        region=region,
        day=day,
        action=action,
        title_fa=title_fa.strip()[:160] or "تعطیل رسمی",
        title_en=title_en.strip()[:160] or "Public holiday",
        created_by=staff.id,
        created_at=datetime.now(UTC),
    )
    session.add(override)
    await outbox.emit(
        session,
        "core.reference.released",
        key=f"holidays:{region}:{day.year}",
        data={"kind": "holidays", "region": region, "year": day.year, "version": override.id},
    )
    return override
