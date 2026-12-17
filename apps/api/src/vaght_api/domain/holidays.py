"""Holidays, sudden closures and company closures as day-level closures (spec §3 "تعطیلات رسمی").

- ``official`` and ``lunar`` days come from a published ``HolidaySet`` of a region and Jalali year.
- A lunar holiday that is not yet announced is ``tentative``: its day in the official calendar is
  closed, and the *next* day is only labelled "احتمال تعطیلی" (possible holiday), not closed.
- A published, not retracted, sudden closure closes its dates in its regions for every schedule
  that respects sudden closures and listed one of its scopes (default: only ``all``).
- A company closure (``OrgClosure``) closes team event types and members' hours.
- A host who explicitly adds hours on a date reopens it (see ``slots.day_hours``).

A region is a prefix path: ``IR`` (the country) contains ``IR-THR`` (a province) which contains
``IR-THR-TEH`` (a city). A schedule with no region has no Iranian holidays (hosts abroad).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from vaght_api.domain.slots import DayClosure

SCOPES = ("all", "government", "education", "banks")
CAUSES = ("pollution", "energy", "weather", "mourning", "emergency", "other")


@dataclass(frozen=True, slots=True)
class HolidayDay:
    day: date
    title_fa: str
    title_en: str = ""
    kind: str = "official"  # official | lunar
    tentative: bool = False


@dataclass(frozen=True, slots=True)
class Closure:
    """A sudden closure as the engine needs it (the stored row has more)."""

    id: str
    regions: tuple[str, ...]
    dates: tuple[date, ...]
    scopes: tuple[str, ...]
    cause: str = "other"
    status: str = "published"


def region_matches(closure_region: str, schedule_region: str | None) -> bool:
    """``IR`` matches every Iranian region; ``IR-THR`` matches itself and cities inside it."""
    if not schedule_region:
        return False
    a, b = closure_region.upper(), schedule_region.upper()
    return b == a or b.startswith(a + "-")


def holiday_region_applies(set_region: str, schedule_region: str | None) -> bool:
    return region_matches(set_region, schedule_region)


def day_closures(
    *,
    region: str | None,
    holidays: Iterable[HolidayDay] = (),
    closures: Iterable[Closure] = (),
    respect_sudden: bool = True,
    scopes: Sequence[str] = ("all",),
    org_days: Iterable[date] = (),
) -> dict[date, DayClosure]:
    """Every closed (or labelled) day for one schedule."""
    out: dict[date, DayClosure] = {}
    if region:
        for h in holidays:
            kind = "lunar" if h.kind == "lunar" else "official"
            out[h.day] = DayClosure(kind, h.title_fa, h.tentative)  # type: ignore[arg-type]
            if h.tentative:
                nxt = h.day + timedelta(days=1)
                if nxt not in out:
                    out[nxt] = DayClosure("lunar", "احتمال تعطیلی", True, closes=False)
        # an announced day wins over a "possible" label of the previous holiday
        for h in holidays:
            out[h.day] = DayClosure(
                "lunar" if h.kind == "lunar" else "official", h.title_fa, h.tentative
            )
    if respect_sudden and region:
        mine = set(scopes)
        for c in closures:
            if c.status != "published" or not mine.intersection(c.scopes):
                continue
            if not any(region_matches(r, region) for r in c.regions):
                continue
            for day in c.dates:
                out[day] = DayClosure("sudden", c.cause)
    for day in org_days:
        out[day] = DayClosure("org", "")
    return out


def label_for(closure: DayClosure | None) -> dict[str, object] | None:
    """What a booking page labels a day with: official, sudden or possible holiday."""
    if closure is None:
        return None
    kind = "possible" if not closure.closes else closure.kind
    return {"kind": kind, "title": closure.title, "tentative": closure.tentative}


def by_day(entries: Iterable[HolidayDay]) -> Mapping[date, HolidayDay]:
    return {e.day: e for e in entries}
