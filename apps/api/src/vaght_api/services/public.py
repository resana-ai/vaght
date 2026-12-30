"""What the public pages need: finding a page, the offered times in the guest's zone and calendar,
and what a booking looks like to the guest (never to anyone else)."""

import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain import slots as engine
from vaght_api.domain.display import both_zones, default_calendar, jalali_iso, when_text
from vaght_api.domain.holidays import label_for
from vaght_api.domain.meetings import visible_detail
from vaght_api.domain.statuses import ACTIVE
from vaght_api.domain.tz import DAY, Interval, zone
from vaght_api.errors import Problem
from vaght_api.models.booking import Booking, EventType, Guest, SchedulingLink
from vaght_api.models.hosting import Host, OrgSettings
from vaght_api.models.ops import EmbedConfig
from vaght_api.problems import not_found
from vaght_api.services import availability as avail
from vaght_api.services.common import bind_tenant, find_across_tenants, unseal
from vaght_api.services.reservations import ReservationStore
from vaght_common.jalali import month_length, to_gregorian


async def host_by_username(session: AsyncSession, username: str) -> Host | None:
    host = await find_across_tenants(
        session, select(Host).where(func.lower(Host.username) == username.lower())
    )
    if host is None or host.status in {"suspended"}:
        return None
    await bind_tenant(session, host.tenant_id)
    return host


async def embed_target(
    session: AsyncSession, embed: EmbedConfig, host: Host
) -> tuple[str | None, str | None]:
    """Resolve a widget and its QR to the same current host or team appointment."""
    if host.status != "active" or embed.tenant_id != host.tenant_id or embed.host_id != host.id:
        raise not_found()
    if embed.target_kind == "page":
        return None, None
    if embed.target_kind != "event_type" or not embed.event_type_id:
        raise not_found()
    et = await session.get(EventType, embed.event_type_id)
    if et is None or et.tenant_id != embed.tenant_id or et.status == "archived":
        raise not_found()
    if et.owner_kind == "team":
        org = await session.get(OrgSettings, embed.tenant_id)
        if org is None or not org.team_page_enabled or not org.slug:
            raise not_found()
        return et.slug, org.slug
    if et.owner_kind != "host" or et.host_id != host.id:
        raise not_found()
    return et.slug, None


async def event_type_by_id(session: AsyncSession, event_type_id: str) -> EventType:
    et = await find_across_tenants(session, select(EventType).where(EventType.id == event_type_id))
    if et is None or et.status == "archived":
        raise not_found()
    await bind_tenant(session, et.tenant_id)
    if et.owner_kind == "host":
        host = await session.get(Host, et.host_id)
        if host is None or host.status == "suspended":
            raise not_found()
    return et


async def org_by_slug(session: AsyncSession, slug: str) -> OrgSettings | None:
    org = await find_across_tenants(
        session, select(OrgSettings).where(func.lower(OrgSettings.slug) == slug.lower())
    )
    if org is None or not org.team_page_enabled:
        return None
    await bind_tenant(session, org.tenant_id)
    return org


def event_type_public(
    et: EventType, host: Host | None, *, paid_label: bool = True
) -> dict[str, Any]:
    """The guest-visible event type: the kinds of places, not their addresses or links."""
    return {
        "id": et.id,
        "slug": et.slug,
        "title": et.title,
        "description": et.description,
        "kind": et.kind,
        "durations": et.durations,
        "locations": [{"kind": loc["kind"], "label": loc.get("label")} for loc in et.locations],
        "questions": [
            {k: q.get(k) for k in ("id", "label_fa", "label_en", "type", "required", "options")}
            for q in et.questions
        ],
        "require_phone_otp": et.require_phone_otp,
        "requires_approval": et.requires_approval,
        "contact_required": et.contact_required,
        "privacy_note": et.privacy_note,
        "paid": bool(et.price),
        "accent": et.accent,
        "status": et.status,
        "host": None
        if host is None
        else {
            "display_name": host.display_name,
            "username": host.username,
            "headline": host.headline,
            "time_zone": host.time_zone,
        },
        "time_zone": et.time_zone or (host.time_zone if host else "Asia/Tehran"),
    }


def tz_or_default(tz: str | None, fallback: str = "Asia/Tehran") -> str:
    from vaght_api.domain.tz import is_zone

    if not tz:
        return fallback
    if not is_zone(tz):
        raise Problem(422, "validation-error", "Unknown time zone", detail=tz[:60])
    return tz


# --- the offered times -----------------------------------------------------------------------


class SlotCache:
    """60 seconds, invalidated by every change that could alter an answer (spec §3 "کش و ابطال")."""

    def __init__(self, ttl: float = 60.0) -> None:
        self._ttl = ttl
        self._items: dict[tuple[Any, ...], tuple[float, Any]] = {}

    def get(self, key: tuple[Any, ...]) -> Any | None:
        item = self._items.get(key)
        if item and item[0] > time.monotonic():
            return item[1]
        self._items.pop(key, None)
        return None

    def put(self, key: tuple[Any, ...], value: Any) -> None:
        if len(self._items) > 5000:
            self._items.clear()
        self._items[key] = (time.monotonic() + self._ttl, value)

    def invalidate(self) -> None:
        self._items.clear()


@dataclass(slots=True)
class DayOut:
    day: date
    slots: list[engine.Slot]
    label: dict[str, object] | None


def local_range(first: date, last: date, tz: str) -> Interval:
    return avail.month_window(first, last, tz)


async def offered(
    session: AsyncSession,
    et: EventType,
    *,
    first: date,
    last: date,
    tz: str,
    duration_min: int | None = None,
    link: SchedulingLink | None = None,
    store: ReservationStore | None = None,
    device: str | None = None,
    now: datetime | None = None,
) -> tuple[list[DayOut], avail.Plan, avail.Loaded]:
    """Free times between two dates of the guest's zone (inclusive), grouped by the guest's day,
    with the closure label of each day. The guest never learns why a time is missing."""
    now = now or clock.now()
    if last < first or (last - first).days >= 45:
        raise Problem(422, "validation-error", "Range too long", detail="at most 45 days")
    plan = await avail.plan_for(session, et, duration_min=duration_min, link=link, now=now)
    query = local_range(first, last, tz)
    held = list(await store.active(plan.host_ids, exclude_device=device)) if store else []
    slots, loaded = await avail.compute(
        session, plan, query, now=now, own_link_id=link.id if link else None, reservations=held
    )
    grouped = avail.group_by_day(slots, tz)
    label_host = next(iter(plan.team.required), None) or next(
        (m.host_id for p in plan.team.pools for m in p.members), None
    )
    closures = loaded.inputs[label_host].closures if label_host in loaded.inputs else {}
    host_tz = loaded.inputs[label_host].tz if label_host in loaded.inputs else tz
    days: list[DayOut] = []
    day = first
    while day <= last:
        # a day's label is read on the host's calendar day of the day's middle
        noon = datetime.combine(day, datetime.min.time(), tzinfo=zone(tz)).astimezone(
            UTC
        ) + timedelta(hours=12)
        days.append(
            DayOut(
                day,
                grouped.get(day, []),
                label_for(closures.get(noon.astimezone(zone(host_tz)).date())),
            )
        )
        day += timedelta(days=1)
    return days, plan, loaded


def slot_out(slot: engine.Slot, tz: str, host_tz: str) -> dict[str, str]:
    return {
        "start": slot.start.isoformat().replace("+00:00", "Z"),
        "end": slot.end.isoformat().replace("+00:00", "Z"),
        "local": slot.start.astimezone(zone(tz)).strftime("%H:%M"),
        "host_local": slot.start.astimezone(zone(host_tz)).strftime("%H:%M"),
    }


def month_days(cal: str, month: str) -> tuple[date, date]:
    """``2026-10`` (Gregorian) or ``1405-07`` (Jalali) → first and last Gregorian date."""
    try:
        y, m = (int(p) for p in month.split("-"))
        if cal == "jalali":
            return to_gregorian(y, m, 1), to_gregorian(y, m, month_length(y, m))
        first = date(y, m, 1)
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        return first, nxt - DAY
    except (ValueError, TypeError) as exc:
        raise Problem(422, "validation-error", "Invalid month", detail=month[:20]) from exc


def display_for(booking: Booking, host: Host, locale: str) -> dict[str, str]:
    cal = booking.guest_calendar or default_calendar(booking.guest_time_zone, locale)
    return {
        "guest": when_text(booking.start_at, booking.guest_time_zone, cal, locale),
        "host": when_text(booking.start_at, host.time_zone, host.calendar_system, host.locale),
        "host_guest_calendar": when_text(booking.start_at, host.time_zone, cal, locale),
        "both": both_zones(booking.start_at, host.time_zone, booking.guest_time_zone, locale),
    }


async def booking_view(
    session: AsyncSession, booking: Booking, guest: Guest, *, now: datetime | None = None
) -> dict[str, Any]:
    """The guest's own page: what they booked, where, and whether they can still change it."""
    now = now or clock.now()
    et = await session.get(EventType, booking.event_type_id)
    host = await session.get(Host, booking.host_ids[0])
    assert et is not None  # noqa: S101 - foreign keys guarantee both
    assert host is not None  # noqa: S101
    cutoff = timedelta(
        minutes=int(
            (booking.policy_snapshot or {}).get(
                "self_service_cutoff_min", et.self_service_cutoff_min
            )
        )
    )
    can_change = (
        booking.status in ACTIVE and booking.start_at - now >= cutoff and booking.start_at > now
    )
    names: list[str] = []
    if (
        et.kind == "one_on_one"
        or (await session.get(OrgSettings, booking.tenant_id) or OrgSettings()).show_members
    ):
        for host_id in booking.host_ids:
            other = await session.get(Host, host_id)
            if other is not None:
                names.append(other.display_name)
    location: dict[str, Any] = {"kind": booking.location_kind}
    if booking.status in ACTIVE | {"completed"}:
        location.update(
            visible_detail(booking.location_kind, booking.status, booking.location_detail)
        )
    return {
        "id": booking.id,
        "status": booking.status,
        "event_type": {"id": et.id, "title": et.title, "duration_min": booking.duration_min},
        "host_names": names or None,
        "start": booking.start_at.isoformat().replace("+00:00", "Z"),
        "end": booking.end_at.isoformat().replace("+00:00", "Z"),
        "guest_time_zone": booking.guest_time_zone,
        "guest_calendar": booking.guest_calendar,
        "host_time_zone": host.time_zone,
        "display": display_for(booking, host, guest.locale),
        "location": location,
        "calendar_write": booking.calendar_write,
        "guest": {"name": guest.name, "locale": guest.locale},
        "can_change": can_change,
        "change_deadline": (booking.start_at - cutoff).isoformat().replace("+00:00", "Z"),
        "reschedules_left": max(0, 3 - booking.reschedule_count),
        "attendance_confirmed": booking.attendance_confirmed_at is not None,
        "event_type_id": et.id,
        "host_note": et.host_note,
    }


_ = defaultdict, jalali_iso, unseal
