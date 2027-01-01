"""The host's own account: profile, address, settings, event types, schedules, alerts."""

from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import func, select

from vaght_api import clock
from vaght_api.access import Access, access
from vaght_api.concurrency import check_if_match, set_etag
from vaght_api.deps import PlatformDep, TenantDB
from vaght_api.domain import slots as engine
from vaght_api.domain.display import default_calendar
from vaght_api.domain.meetings import HOST_LINKS, PRIVATE_LOCATIONS, checked_link
from vaght_api.domain.statuses import ACTIVE
from vaght_api.domain.tz import DAY, MIN, Interval, is_zone, local_day_bounds, zone
from vaght_api.domain.usernames import (
    LOCK_DAYS,
    MAX_CHANGES_PER_YEAR,
    REDIRECT_DAYS,
    is_sensitive,
    validate,
)
from vaght_api.errors import Problem, problem_responses
from vaght_api.i18n import request_language
from vaght_api.idempotency import IdempotentRoute
from vaght_api.ids import new_id
from vaght_api.listing import Counted, contains, folded, listing
from vaght_api.models.booking import Booking, EventType, Pool
from vaght_api.models.hosting import (
    CalendarLink,
    DateOverride,
    Host,
    HostSettings,
    Notice,
    OrgSettings,
    Schedule,
    UsernameHistory,
)
from vaght_api.models.ops import OpsRelease
from vaght_api.pagination import Cursor, Limit, Page
from vaght_api.problems import not_found
from vaght_api.schemas import host as s
from vaght_api.services import availability as avail
from vaght_api.services import plans
from vaght_api.services.calendars import close_notice, zoom_available
from vaght_api.services.common import get
from vaght_api.services.events import audit
from vaght_api.services.public import SlotCache
from vaght_api.settings import get_settings
from vaght_common.phone import normalize_phone

router = APIRouter(route_class=IdempotentRoute)
STD = problem_responses(401, 403, 404, 409, 422)
IfMatch = Annotated[str | None, Header(alias="If-Match")]

TEMPLATES = [
    {
        "id": "consult-30",
        "title_fa": "مشاوره‌ی ۳۰ دقیقه‌ای",
        "title_en": "30-minute consultation",
        "durations": [30],
        "locations": [{"kind": "custom", "label": "لینک جلسه"}],
        "buffer_after": 10,
    },
    {
        "id": "intro-15",
        "title_fa": "آشنایی ۱۵ دقیقه‌ای",
        "title_en": "15-minute intro",
        "durations": [15],
        "locations": [{"kind": "phone", "label": "تماس تلفنی"}],
        "buffer_after": 5,
    },
    {
        "id": "phone-interview-20",
        "title_fa": "مصاحبه‌ی تلفنی ۲۰ دقیقه‌ای",
        "title_en": "20-minute phone screen",
        "durations": [20],
        "locations": [{"kind": "phone", "phone_by": "host"}],
        "buffer_after": 10,
    },
    {
        "id": "tech-interview-60",
        "title_fa": "مصاحبه‌ی فنی ۶۰ دقیقه‌ای",
        "title_en": "60-minute technical interview",
        "durations": [60],
        "locations": [{"kind": "custom"}],
        "buffer_before": 10,
        "buffer_after": 15,
    },
]


def host_out(host: Host) -> dict[str, Any]:
    return {
        "id": host.id,
        "user_id": host.user_id,
        "username": host.username,
        "display_name": host.display_name,
        "headline": host.headline,
        "time_zone": host.time_zone,
        "locale": host.locale,
        "calendar_system": host.calendar_system,
        "status": host.status,
        "email": host.email,
        "phone": host.phone,
        "version": host.version,
        "created_at": host.created_at,
    }


def settings_out(row: HostSettings) -> dict[str, Any]:
    return {
        "host_id": row.host_id,
        "notify_channels": row.notify_channels,
        "daily_digest_at": row.daily_digest_at,
        "guest_as_attendee": row.guest_as_attendee,
        "stale_calendar_policy": row.stale_calendar_policy,
        "max_open_bookings_per_phone": row.max_open_bookings_per_phone,
        "reminder_offsets": row.reminder_offsets,
        "guest_retention_months": row.guest_retention_months,
        "max_per_day": row.max_per_day,
        "version": row.version,
    }


def event_type_out(et: EventType, *, viewer: Access | None = None) -> dict[str, Any]:
    editable = viewer is None or (
        viewer.can_coordinate(et.coordinator_ids)
        if et.owner_kind == "team"
        else viewer.host is not None and viewer.host.id == et.host_id
    )
    return {
        "id": et.id,
        "owner": et.owner_kind,
        "host_id": et.host_id,
        "slug": et.slug,
        "title": et.title,
        "description": et.description,
        "kind": et.kind,
        "status": et.status,
        "durations": et.durations,
        "slot_step_min": et.slot_step_min,
        "locations": [
            loc
            if editable or loc.get("kind") not in PRIVATE_LOCATIONS
            else {"kind": loc["kind"], "label": loc.get("label")}
            for loc in et.locations
        ],
        "buffer_before": et.buffer_before,
        "buffer_after": et.buffer_after,
        "min_notice_min": et.min_notice_min,
        "window_days": et.window_days,
        "daily_cap": et.daily_cap,
        "weekly_cap": et.weekly_cap,
        "questions": et.questions,
        "require_phone_otp": et.require_phone_otp,
        "schedule_id": et.schedule_id,
        "self_service_cutoff_min": et.self_service_cutoff_min,
        "allow_agent_bookings": et.allow_agent_bookings,
        "stale_calendar_policy": et.stale_calendar_policy,
        "requires_approval": et.requires_approval,
        "price": et.price,
        "host_note": et.host_note,
        "privacy_note": et.privacy_note,
        "contact_required": et.contact_required,
        "accent": et.accent,
        "pool_id": et.pool_id,
        "required_host_ids": et.required_host_ids,
        "pool_any_of": et.pool_any_of,
        "coordinator_ids": et.coordinator_ids,
        "time_zone": et.time_zone,
        "version": et.version,
        "created_at": et.created_at,
        "updated_at": et.updated_at,
    }


def schedule_out(sch: Schedule, overrides: list[DateOverride] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": sch.id,
        "host_id": sch.host_id,
        "name": sch.name,
        "time_zone": sch.time_zone,
        "rules": sch.rules,
        "is_default": sch.is_default,
        "active_from": sch.active_from,
        "active_to": sch.active_to,
        "region": sch.region,
        "respect_holidays": sch.respect_holidays,
        "respect_sudden_closures": sch.respect_sudden_closures,
        "closure_scopes": sch.closure_scopes,
        "version": sch.version,
    }
    if overrides is not None:
        out["overrides"] = [
            {"date": o.date, "kind": o.kind, "intervals": o.intervals, "note": o.note}
            for o in overrides
        ]
    return out


def cache_of(request: Request) -> SlotCache:
    cache: SlotCache = request.app.state.slot_cache
    return cache


DEFAULT_RULES = [
    *({"weekday": d, "start": "09:00", "end": "17:00"} for d in range(5)),
    {"weekday": 5, "start": "09:00", "end": "13:00"},
]


# --- the host and the address ---------------------------------------------------------------------


@router.post(
    "/host",
    status_code=201,
    tags=["host"],
    responses=STD,
    summary="Create the caller's booking page (onboarding)",
)
async def create_host(
    body: s.HostCreate,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.event_types:write", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    who.require_member()
    if who.host is not None:
        raise Problem(409, "conflict", "You already have a booking page")
    if not is_zone(body.time_zone):
        raise Problem(422, "validation-error", "Unknown time zone")
    name = validate(body.username)
    if await session.scalar(
        select(func.count()).select_from(Host).where(func.lower(Host.username) == name)
    ):
        raise Problem(409, "username-unavailable", "This address is unavailable")
    await _check_lock(session, name, None)
    if is_sensitive(name) and not await session.get(OpsRelease, name):
        raise Problem(409, "username-unavailable", "This address needs approval from operations")
    now = clock.now()
    host = Host(
        id=new_id("hst"),
        tenant_id=who.tenant_id,
        user_id=who.user_id,
        username=name,
        display_name=body.display_name.strip(),
        headline=body.headline,
        time_zone=body.time_zone,
        locale=body.locale,
        calendar_system=body.calendar_system or default_calendar(body.time_zone, body.locale),
        email=body.email,
        phone=normalize_phone(body.phone) if body.phone else None,
        created_at=now,
        updated_at=now,
        onboarded_at=now,
    )
    session.add(host)
    await session.flush()
    session.add(
        HostSettings(host_id=host.id, tenant_id=who.tenant_id, created_at=now, updated_at=now)
    )
    region = body.region if body.time_zone == "Asia/Tehran" else None
    session.add(
        Schedule(
            id=new_id("sch"),
            tenant_id=who.tenant_id,
            host_id=host.id,
            name="ساعات کاری" if body.locale == "fa" else "Working hours",
            time_zone=body.time_zone,
            rules=DEFAULT_RULES
            if body.time_zone == "Asia/Tehran"
            else [{"weekday": d, "start": "09:00", "end": "17:00"} for d in (1, 2, 3, 4, 5)],
            is_default=True,
            region=region,
            created_at=now,
            updated_at=now,
        )
    )
    session.add(
        CalendarLink(
            id=new_id("cal"),
            tenant_id=who.tenant_id,
            host_id=host.id,
            provider="internal",
            label="تقویم وقت" if body.locale == "fa" else "Vaght calendar",
            calendar_ref="internal",
            check_conflicts=True,
            write_target=False,
            scope_level="freebusy",
            last_synced_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    if await session.get(OrgSettings, who.tenant_id) is None:
        session.add(OrgSettings(tenant_id=who.tenant_id, created_at=now, updated_at=now))
    audit(session, who.principal, tenant_id=who.tenant_id, action="host.created", target=host.id)
    set_etag(response, host.version)
    return host_out(host)


async def _check_lock(session: TenantDB, name: str, host_id: str | None) -> None:
    from vaght_api.services.common import find_across_tenants

    held = await find_across_tenants(
        session,
        select(UsernameHistory).where(
            func.lower(UsernameHistory.old_username) == name,
            UsernameHistory.locked_until > clock.now(),
        ),
    )
    if held is not None and held.host_id != host_id:
        raise Problem(409, "username-unavailable", "This address is unavailable")
    taken = await find_across_tenants(
        session, select(Host).where(func.lower(Host.username) == name)
    )
    if taken is not None and taken.id != host_id:
        raise Problem(409, "username-unavailable", "This address is unavailable")


@router.get(
    "/host",
    tags=["host"],
    responses=STD,
    summary="The caller's host profile (404 until onboarding)",
)
async def get_host(
    response: Response, who: Annotated[Access, Depends(access("vaght.event_types:read"))]
) -> Any:
    who.require_member()
    if who.host is None:
        raise Problem(404, "not-found", "No booking page yet", onboarding=True)
    set_etag(response, who.host.version)
    return host_out(who.host)


@router.patch("/host", tags=["host"], responses=STD)
async def patch_host(
    body: s.HostPatch,
    response: Response,
    if_match: IfMatch,
    who: Annotated[Access, Depends(access("vaght.event_types:write", human=True))],
    session: TenantDB,
) -> Any:
    host = who.require_host()
    host = await get(session, Host, host.id, lock=True)
    check_if_match(if_match, host.version)
    changes = body.model_dump(exclude_unset=True)
    if "time_zone" in changes and not is_zone(changes["time_zone"]):
        raise Problem(422, "validation-error", "Unknown time zone")
    if changes.get("phone"):
        changes["phone"] = normalize_phone(changes["phone"])
    for key, value in changes.items():
        setattr(host, key, value)
    host.version += 1
    cache_of_request = None  # noqa: F841
    set_etag(response, host.version)
    return host_out(host)


@router.post(
    "/host/username",
    tags=["host"],
    responses=STD,
    summary="Change the address: 3 times a year, the old one redirects for 90 days",
)
async def change_username(
    body: s.UsernameIn,
    who: Annotated[Access, Depends(access("vaght.event_types:write", human=True))],
    session: TenantDB,
) -> Any:
    host = await get(session, Host, who.require_host().id, lock=True)
    name = validate(body.username)
    if name == host.username.lower():
        return host_out(host)
    year = await session.scalar(
        select(func.count())
        .select_from(UsernameHistory)
        .where(
            UsernameHistory.host_id == host.id,
            UsernameHistory.changed_at > clock.now() - timedelta(days=365),
        )
    )
    if (year or 0) >= MAX_CHANGES_PER_YEAR:
        raise Problem(409, "username-unavailable", "At most three changes a year")
    await _check_lock(session, name, host.id)
    if is_sensitive(name) and not await session.get(OpsRelease, name):
        raise Problem(409, "username-unavailable", "This address needs approval from operations")
    now = clock.now()
    session.add(
        UsernameHistory(
            id=new_id("unh"),
            tenant_id=host.tenant_id,
            old_username=host.username,
            host_id=host.id,
            changed_at=now,
            redirect_until=now + timedelta(days=REDIRECT_DAYS),
            locked_until=now + timedelta(days=LOCK_DAYS),
        )
    )
    host.username = name
    host.version += 1
    return host_out(host)


async def _settings(session: TenantDB, host: Host) -> HostSettings:
    row = await session.get(HostSettings, host.id)
    if row is None:
        row = HostSettings(
            host_id=host.id,
            tenant_id=host.tenant_id,
            created_at=clock.now(),
            updated_at=clock.now(),
        )
        session.add(row)
        await session.flush()
    return row


@router.get("/host/settings", tags=["host"], responses=STD)
async def get_settings_(
    response: Response,
    who: Annotated[Access, Depends(access("vaght.schedules:read"))],
    session: TenantDB,
) -> Any:
    row = await _settings(session, who.require_host())
    set_etag(response, row.version)
    return settings_out(row)


@router.patch("/host/settings", tags=["host"], responses=STD)
async def patch_settings(
    body: s.SettingsPatch,
    response: Response,
    if_match: IfMatch,
    who: Annotated[Access, Depends(access("vaght.schedules:write", human=True))],
    session: TenantDB,
) -> Any:
    row = await _settings(session, who.require_host())
    check_if_match(if_match, row.version)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    row.version += 1
    set_etag(response, row.version)
    return settings_out(row)


# --- alerts and the overview ---------------------------------------------------------------------


def notice_out(n: Notice) -> dict[str, Any]:
    return {
        "id": n.id,
        "kind": n.kind,
        "severity": n.severity,
        "subject_id": n.subject_id,
        "data": n.data,
        "created_at": n.created_at,
        "resolved_at": n.resolved_at,
    }


@router.get(
    "/host/notices",
    tags=["host"],
    responses=STD,
    summary="Alerts: conflicts, a calendar that stopped, closures",
)
async def notices(
    who: Annotated[Access, Depends(access("vaght.schedules:read"))],
    session: TenantDB,
    open_only: bool = True,
) -> Any:
    host = who.require_host()
    stmt = (
        select(Notice)
        .where(Notice.host_id == host.id)
        .order_by(Notice.created_at.desc())
        .limit(100)
    )
    if open_only:
        stmt = stmt.where(Notice.resolved_at.is_(None))
    return {"items": [notice_out(n) for n in (await session.scalars(stmt)).all()]}


@router.post("/host/notices/{notice_id}/resolve", status_code=204, tags=["host"], responses=STD)
async def resolve_notice(
    notice_id: str,
    who: Annotated[Access, Depends(access("vaght.schedules:write", human=True))],
    session: TenantDB,
) -> Response:
    host = who.require_host()
    row = await get(session, Notice, notice_id)
    if row.host_id != host.id:
        raise not_found()
    row.resolved_at = clock.now()
    return Response(status_code=204)


@router.get(
    "/host/overview",
    tags=["host"],
    responses=STD,
    summary="Today, this week and what needs attention",
)
async def overview(
    who: Annotated[Access, Depends(access("vaght.bookings:read"))], session: TenantDB
) -> Any:
    host = who.require_host()
    now = clock.now()
    tz = zone(host.time_zone)
    today = now.astimezone(tz).date()
    day = local_day_bounds(today, tz)
    week_end = local_day_bounds(today + timedelta(days=6), tz).end
    rows = (
        await session.scalars(
            select(Booking)
            .where(
                Booking.host_ids.contains([host.id]),
                Booking.status.in_(tuple(ACTIVE | {"completed", "no_show"})),
                Booking.start_at >= day.start,
                Booking.start_at < week_end,
            )
            .order_by(Booking.start_at)
        )
    ).all()
    from vaght_api.services.public import booking_view  # noqa: F401 - the card format is the guest's, ours is smaller

    titles = (
        {
            e.id: e.title
            for e in (
                await session.scalars(
                    select(EventType).where(EventType.id.in_({b.event_type_id for b in rows}))
                )
            ).all()
        }
        if rows
        else {}
    )
    from vaght_api.models.booking import Guest

    guests = (
        {
            g.booking_id: g.name
            for g in (
                await session.scalars(
                    select(Guest).where(Guest.booking_id.in_([b.id for b in rows]))
                )
            ).all()
        }
        if rows
        else {}
    )

    def card(b: Booking) -> dict[str, Any]:
        return {
            "id": b.id,
            "title": titles.get(b.event_type_id, ""),
            "guest_name": guests.get(b.id) or "مهمان حذف‌شده",
            "start": b.start_at,
            "end": b.end_at,
            "status": b.status,
            "location_kind": b.location_kind,
            "source": b.source,
            "conflict": b.conflict_noticed,
            "calendar_write": b.calendar_write,
        }

    links = (
        await session.scalars(
            select(CalendarLink).where(
                CalendarLink.host_id == host.id, CalendarLink.status != "revoked"
            )
        )
    ).all()
    open_notices = (
        await session.scalars(
            select(Notice)
            .where(Notice.host_id == host.id, Notice.resolved_at.is_(None))
            .order_by(Notice.created_at.desc())
        )
    ).all()
    return {
        "today": [card(b) for b in rows if b.start_at < day.end],
        "week": [card(b) for b in rows],
        "notices": [notice_out(n) for n in open_notices],
        "calendars": [
            {
                "id": c.id,
                "provider": c.provider,
                "status": c.status,
                "last_synced_at": c.last_synced_at,
                "last_error": c.last_error,
            }
            for c in links
        ],
        "page_url": f"/{host.username}",
        "time_zone": host.time_zone,
    }


# --- event types ------------------------------------------------------------------------------------


@router.get("/event-type-templates", tags=["event-types"], responses=STD)
async def templates(who: Annotated[Access, Depends(access("vaght.event_types:read"))]) -> Any:
    return {"items": TEMPLATES}


@router.get(
    "/event-types", tags=["event-types"], responses=STD, summary="My event types or the team's"
)
async def list_event_types(
    who: Annotated[Access, Depends(access("vaght.event_types:read"))],
    session: TenantDB,
    limit: Limit = 20,
    cursor: Cursor = None,
    owner: Annotated[str, Query(pattern="^(me|team|all)$")] = "all",
    status: str | None = None,
    q: Annotated[
        str | None, Query(max_length=100, description="Words of the title or the address")
    ] = None,
    minutes: Annotated[int | None, Query(ge=1, le=1440, description="Offers this length")] = None,
    sort: Literal["-created", "created", "title"] = "-created",
) -> Counted[dict[str, Any]]:
    who.require_member()
    stmt = select(EventType).where(
        EventType.tenant_id == who.tenant_id, *contains(q, EventType.title, EventType.slug)
    )
    if minutes:
        stmt = stmt.where(EventType.durations.contains([minutes]))
    if owner == "me":
        stmt = stmt.where(EventType.host_id == (who.host.id if who.host else ""))
    elif owner == "team":
        stmt = stmt.where(EventType.owner_kind == "team")
    else:
        stmt = stmt.where(
            (EventType.owner_kind == "team")
            | (EventType.host_id == (who.host.id if who.host else ""))
        )
    if status:
        stmt = stmt.where(EventType.status == status)
    page = await listing(
        session,
        stmt,
        sorts={"created": EventType.created_at, "title": folded(EventType.title)},
        sort=sort,
        id_=EventType.id,
        limit=limit,
        cursor=cursor,
    )
    return Counted(
        items=[event_type_out(e, viewer=who) for e in page.rows],
        next_cursor=page.next_cursor,
        total=page.total,
    )


def _can_edit(who: Access, et: EventType) -> None:
    if et.owner_kind == "host":
        if who.host is None or who.host.id != et.host_id:
            raise Problem(403, "forbidden", "Only the owner can change this event type")
    else:
        who.require_coordinator(et.coordinator_ids)


async def _validate_event_type(
    session: TenantDB, who: Access, data: dict[str, Any], host_id: str | None, platform: PlatformDep
) -> None:
    org = await session.get(OrgSettings, who.tenant_id)
    allowed = set(org.allowed_locations) if org else set()
    for loc in data.get("locations") or []:
        if loc["kind"] in HOST_LINKS:
            loc["url"] = checked_link(loc["kind"], loc.get("url"))
        if loc["kind"] == "zoom_managed":
            if loc.get("url"):
                raise Problem(422, "invalid-meeting-link", "Core assigns managed Zoom meetings")
            loc.pop("url", None)
            if (
                not host_id
                or not who.host
                or who.host.id != host_id
                or not await zoom_available(platform, get_settings(), who.host)
            ):
                raise Problem(409, "zoom-unavailable", "Zoom requires an enrolled personal host")
        if loc["kind"] == "jitsi":
            if not get_settings().jitsi_base_url:
                raise Problem(409, "jitsi-unavailable", "The Jitsi service is disabled")
            if loc.get("url"):
                raise Problem(
                    422, "invalid-meeting-link", "Jitsi rooms are assigned on confirmation"
                )
        if loc["kind"] == "meet":
            if not get_settings().google_calendar or get_settings().platform_mode != "http":
                raise Problem(409, "meet-unavailable", "Google Meet is not enabled")
            if host_id and not await session.scalar(
                select(CalendarLink.id).where(
                    CalendarLink.host_id == host_id,
                    CalendarLink.provider == "google",
                    CalendarLink.write_target.is_(True),
                    CalendarLink.status == "active",
                    CalendarLink.scope_level == "events",
                    CalendarLink.connection_id.is_not(None),
                )
            ):
                raise Problem(409, "meet-unavailable", "Select a Google calendar with event access")
            loc.pop("url", None)
        if loc["kind"] == "sohbat" and not get_settings().sohbat_available:
            raise Problem(409, "sohbat-unavailable", "Sohbat rooms are not enabled")
        if allowed and loc["kind"] not in allowed:
            raise Problem(
                409, "location-not-allowed", "This place is not allowed by the organisation"
            )
    if data.get("time_zone") and not is_zone(data["time_zone"]):
        raise Problem(422, "validation-error", "Unknown time zone")
    if data.get("schedule_id"):
        sch = await session.get(Schedule, data["schedule_id"])
        if sch is None or (host_id and sch.host_id != host_id):
            raise Problem(422, "validation-error", "Unknown schedule")
    for hid in data.get("required_host_ids") or []:
        if await session.get(Host, hid) is None:
            raise Problem(422, "validation-error", "Unknown host in required_host_ids", detail=hid)
    if data.get("pool_id") and await session.get(Pool, data["pool_id"]) is None:
        raise Problem(422, "validation-error", "Unknown pool")
    for item in data.get("pool_any_of") or []:
        if await session.get(Pool, str(item.get("pool_id"))) is None:
            raise Problem(422, "validation-error", "Unknown pool in pool_any_of")


@router.post("/event-types", status_code=201, tags=["event-types"], responses=STD)
async def create_event_type(
    body: s.EventTypeIn,
    request: Request,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.event_types:write", human=False))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    who.require_member()
    data = body.model_dump()
    owner = data.pop("owner")
    host_id: str | None = None
    if owner == "host":
        host = who.require_host()
        host_id = host.id
        await plans.ensure_event_type_slot(
            session, platform, host
        ) if body.status != "archived" else None
    else:
        who.require_coordinator(body.coordinator_ids)
        await plans.ensure_team_feature(platform, who.tenant_id, "round_robin")
        if body.kind == "round_robin" and not body.pool_id:
            raise Problem(422, "validation-error", "A round-robin event type needs a pool_id")
        if body.kind == "collective" and not (body.required_host_ids or body.pool_any_of):
            raise Problem(422, "validation-error", "A panel needs required hosts or a pool")
        if len(body.required_host_ids) > 8 or len(body.pool_any_of) > 3:
            raise Problem(
                422, "validation-error", "A panel has at most 8 required members and 3 pools"
            )
    await _validate_event_type(session, who, data, host_id, platform)
    clash = await session.scalar(
        select(func.count())
        .select_from(EventType)
        .where(
            EventType.tenant_id == who.tenant_id,
            func.lower(EventType.slug) == body.slug,
            (EventType.host_id == host_id) if owner == "host" else (EventType.owner_kind == "team"),
        )
    )
    if clash:
        raise Problem(409, "conflict", "This slug is already used")
    now = clock.now()
    et = EventType(
        id=new_id("evt"),
        tenant_id=who.tenant_id,
        owner_kind=owner,
        host_id=host_id,
        created_at=now,
        updated_at=now,
        **{
            **data,
            "locations": [loc for loc in data["locations"]],
            "questions": [q for q in data["questions"]],
        },
    )
    if owner == "team" and not et.coordinator_ids:
        et.coordinator_ids = [who.user_id]
    session.add(et)
    # The insert materializes the initial version consumed by the first PATCH.
    await session.flush()
    cache_of(request).invalidate()
    audit(
        session, who.principal, tenant_id=who.tenant_id, action="event_type.created", target=et.id
    )
    response.headers["Location"] = f"/v1/event-types/{et.id}"
    set_etag(response, et.version)
    return event_type_out(et)


@router.get(
    "/event-types/{event_type_id}",
    tags=["event-types"],
    responses=STD,
    summary="One event type, with a live preview of the next free times",
)
async def get_event_type(
    event_type_id: str,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.event_types:read"))],
    session: TenantDB,
) -> Any:
    who.require_member()
    et = await get(session, EventType, event_type_id)
    out = event_type_out(et, viewer=who)
    now = clock.now()
    try:
        plan = await avail.plan_for(session, et, now=now)
        slots, loaded = await avail.compute(session, plan, Interval(now, now + 14 * DAY), now=now)
        out["preview"] = {
            "next_slots": [s_.start for s_ in slots[:8]],
            "stale": loaded.stale,
            "hosts": list(plan.host_ids),
        }
    except Problem:
        out["preview"] = {"next_slots": [], "stale": False, "hosts": []}
    set_etag(response, et.version)
    return out


@router.patch("/event-types/{event_type_id}", tags=["event-types"], responses=STD)
async def patch_event_type(
    event_type_id: str,
    body: s.EventTypePatch,
    request: Request,
    response: Response,
    if_match: IfMatch,
    who: Annotated[Access, Depends(access("vaght.event_types:write"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    et = await get(session, EventType, event_type_id, lock=True)
    _can_edit(who, et)
    check_if_match(if_match, et.version)
    changes = body.model_dump(exclude_unset=True)
    durations = changes.get("durations")
    if durations is not None and (
        any(not 5 <= d <= 480 for d in durations) or len(set(durations)) != len(durations)
    ):
        raise Problem(422, "validation-error", "durations are distinct, 5–480 minutes")
    empty = [k for k, v in changes.items() if v is None and k not in s.EVENT_TYPE_CLEARABLE]
    if empty:
        raise Problem(422, "validation-error", "This field cannot be empty", detail=empty[0])
    if "slug" in changes:
        changes["slug"] = changes["slug"].strip().lower()
        if not s.SLUG.match(changes["slug"]):
            raise Problem(422, "validation-error", "Invalid slug")
    if (
        changes.get("status") in {"active", "hidden"}
        and et.status == "archived"
        and et.owner_kind == "host"
    ):
        await plans.ensure_event_type_slot(
            session, platform, await get(session, Host, et.host_id or "")
        )
    await _validate_event_type(session, who, changes, et.host_id, platform)
    for key, value in changes.items():
        setattr(et, key, value)
    et.version += 1
    cache_of(request).invalidate()
    audit(
        session, who.principal, tenant_id=who.tenant_id, action="event_type.updated", target=et.id
    )
    set_etag(response, et.version)
    return event_type_out(et)


@router.post(
    "/event-types/{event_type_id}/duplicate", status_code=201, tags=["event-types"], responses=STD
)
async def duplicate_event_type(
    event_type_id: str,
    request: Request,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.event_types:write"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    et = await get(session, EventType, event_type_id)
    _can_edit(who, et)
    if et.owner_kind == "host":
        await plans.ensure_event_type_slot(
            session, platform, await get(session, Host, et.host_id or "")
        )
    candidates = []
    for n in range(2, 50):
        suffix = f"-{n}"
        candidates.append(et.slug[: 60 - len(suffix)].rstrip("-") + suffix)
    taken = set(
        await session.scalars(
            select(func.lower(EventType.slug)).where(
                EventType.tenant_id == et.tenant_id,
                func.lower(EventType.slug).in_(candidates),
                EventType.host_id == et.host_id
                if et.owner_kind == "host"
                else EventType.owner_kind == "team",
            )
        )
    )
    slug = next((value for value in candidates if value not in taken), None)
    if slug is None:
        raise Problem(409, "conflict", "No unused address for this copy")
    label = " (copy)" if request_language(request) == "en" else " (کپی)"
    now = clock.now()
    copy = EventType(
        id=new_id("evt"),
        tenant_id=et.tenant_id,
        owner_kind=et.owner_kind,
        host_id=et.host_id,
        slug=slug,
        title=et.title[: 120 - len(label)].rstrip() + label,
        description=et.description,
        kind=et.kind,
        status="hidden",
        durations=list(et.durations),
        slot_step_min=et.slot_step_min,
        locations=list(et.locations),
        buffer_before=et.buffer_before,
        buffer_after=et.buffer_after,
        min_notice_min=et.min_notice_min,
        window_days=et.window_days,
        daily_cap=et.daily_cap,
        weekly_cap=et.weekly_cap,
        questions=list(et.questions),
        require_phone_otp=et.require_phone_otp,
        schedule_id=et.schedule_id,
        self_service_cutoff_min=et.self_service_cutoff_min,
        allow_agent_bookings=et.allow_agent_bookings,
        stale_calendar_policy=et.stale_calendar_policy,
        requires_approval=et.requires_approval,
        host_note=et.host_note,
        privacy_note=et.privacy_note,
        contact_required=et.contact_required,
        accent=et.accent,
        pool_id=et.pool_id,
        required_host_ids=list(et.required_host_ids),
        pool_any_of=list(et.pool_any_of),
        coordinator_ids=list(et.coordinator_ids),
        time_zone=et.time_zone,
        created_at=now,
        updated_at=now,
    )
    session.add(copy)
    await session.flush()
    set_etag(response, copy.version)
    cache_of(request).invalidate()
    return event_type_out(copy)


# --- schedules ---------------------------------------------------------------------------------------


async def _own_schedule(
    session: TenantDB, who: Access, schedule_id: str, lock: bool = False
) -> Schedule:
    host = who.require_host()
    sch = await get(session, Schedule, schedule_id, lock=lock)
    if sch.host_id != host.id:
        raise not_found()
    return sch


@router.get("/schedules", tags=["schedules"], responses=STD)
async def list_schedules(
    who: Annotated[Access, Depends(access("vaght.schedules:read"))], session: TenantDB
) -> Any:
    host = who.require_host()
    rows = (
        await session.scalars(
            select(Schedule)
            .where(Schedule.host_id == host.id)
            .order_by(Schedule.is_default.desc(), Schedule.created_at)
        )
    ).all()
    overrides = (
        (
            await session.scalars(
                select(DateOverride)
                .where(DateOverride.schedule_id.in_([r.id for r in rows]))
                .order_by(DateOverride.date)
            )
        ).all()
        if rows
        else []
    )
    return {
        "items": [schedule_out(r, [o for o in overrides if o.schedule_id == r.id]) for r in rows]
    }


@router.post("/schedules", status_code=201, tags=["schedules"], responses=STD)
async def create_schedule(
    body: s.ScheduleIn,
    request: Request,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.schedules:write"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    host = who.require_host()
    if not is_zone(body.time_zone):
        raise Problem(422, "validation-error", "Unknown time zone")
    await plans.ensure_schedule_slot(session, platform, host)
    now = clock.now()
    if body.is_default:
        for other in (
            await session.scalars(
                select(Schedule).where(Schedule.host_id == host.id, Schedule.is_default.is_(True))
            )
        ).all():
            other.is_default = False
        await session.flush()
    sch = Schedule(
        id=new_id("sch"),
        tenant_id=who.tenant_id,
        host_id=host.id,
        name=body.name,
        time_zone=body.time_zone,
        rules=[r.model_dump() for r in body.rules],
        is_default=body.is_default,
        active_from=body.active_from,
        active_to=body.active_to,
        region=body.region,
        respect_holidays=body.respect_holidays,
        respect_sudden_closures=body.respect_sudden_closures,
        closure_scopes=list(body.closure_scopes),
        created_at=now,
        updated_at=now,
    )
    session.add(sch)
    await session.flush()
    cache_of(request).invalidate()
    set_etag(response, sch.version)
    return schedule_out(sch, [])


@router.patch("/schedules/{schedule_id}", tags=["schedules"], responses=STD)
async def patch_schedule(
    schedule_id: str,
    body: s.SchedulePatch,
    request: Request,
    response: Response,
    if_match: IfMatch,
    who: Annotated[Access, Depends(access("vaght.schedules:write"))],
    session: TenantDB,
) -> Any:
    sch = await _own_schedule(session, who, schedule_id, lock=True)
    check_if_match(if_match, sch.version)
    changes = body.model_dump(exclude_unset=True)
    if "time_zone" in changes and not is_zone(changes["time_zone"]):
        raise Problem(422, "validation-error", "Unknown time zone")
    if "rules" in changes and changes["rules"] is not None:
        changes["rules"] = [r if isinstance(r, dict) else r.model_dump() for r in changes["rules"]]
    for key, value in changes.items():
        setattr(sch, key, value)
    if sch.active_from and sch.active_to and sch.active_to < sch.active_from:
        raise Problem(422, "validation-error", "active_to is before active_from")
    sch.version += 1
    cache_of(request).invalidate()
    set_etag(response, sch.version)
    return schedule_out(sch)


@router.delete("/schedules/{schedule_id}", status_code=204, tags=["schedules"], responses=STD)
async def delete_schedule(
    schedule_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.schedules:write"))],
    session: TenantDB,
) -> Response:
    sch = await _own_schedule(session, who, schedule_id, lock=True)
    if sch.is_default:
        raise Problem(409, "conflict", "The default schedule cannot be deleted")
    if await session.scalar(
        select(func.count()).select_from(EventType).where(EventType.schedule_id == sch.id)
    ):
        raise Problem(409, "conflict", "Event types still use this schedule")
    await session.delete(sch)
    cache_of(request).invalidate()
    return Response(status_code=204)


@router.put(
    "/schedules/{schedule_id}/overrides/{day}",
    tags=["schedules"],
    responses=STD,
    summary="One date: closed, extra hours or only these hours",
)
async def put_override(
    schedule_id: str,
    day: str,
    body: s.OverrideIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.schedules:write"))],
    session: TenantDB,
) -> Any:
    from datetime import date

    sch = await _own_schedule(session, who, schedule_id)
    try:
        when = date.fromisoformat(day)
    except ValueError as exc:
        raise Problem(422, "validation-error", "date is YYYY-MM-DD") from exc
    row = await session.get(DateOverride, (sch.id, when))
    if row is None:
        row = DateOverride(
            schedule_id=sch.id,
            date=when,
            tenant_id=who.tenant_id,
            kind=body.kind,
            intervals=body.intervals,
            note=body.note,
        )
        session.add(row)
    else:
        row.kind, row.intervals = body.kind, body.intervals
        if "note" in body.model_fields_set:  # not sent: the note stays
            row.note = body.note
    cache_of(request).invalidate()
    return {"date": when, "kind": row.kind, "intervals": row.intervals, "note": row.note}


@router.delete(
    "/schedules/{schedule_id}/overrides/{day}", status_code=204, tags=["schedules"], responses=STD
)
async def delete_override(
    schedule_id: str,
    day: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.schedules:write"))],
    session: TenantDB,
) -> Response:
    from datetime import date

    sch = await _own_schedule(session, who, schedule_id)
    try:
        when = date.fromisoformat(day)
    except ValueError as exc:
        raise Problem(422, "validation-error", "date is YYYY-MM-DD") from exc
    row = await session.get(DateOverride, (sch.id, when))
    if row is not None:
        await session.delete(row)
    cache_of(request).invalidate()
    return Response(status_code=204)


# --- explain and team queries -------------------------------------------------------------------------


@router.get(
    "/availability/explain",
    tags=["availability"],
    responses=STD,
    summary="Why is this time not offered? (the host's view, with codes)",
)
async def explain(
    event_type_id: str,
    start: str,
    who: Annotated[Access, Depends(access("vaght.availability:read"))],
    session: TenantDB,
    host_id: str | None = None,
) -> Any:
    from datetime import datetime

    et = await get(session, EventType, event_type_id)
    if et.owner_kind == "host":
        if who.host is None or who.host.id != et.host_id:
            raise Problem(403, "forbidden", "Only the host can see this")
    else:
        who.require_coordinator(et.coordinator_ids)
    try:
        at = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError as exc:
        raise Problem(422, "validation-error", "start is RFC 3339") from exc
    if at.tzinfo is None:
        raise Problem(422, "validation-error", "start needs a time zone")
    now = clock.now()
    plan = await avail.plan_for(session, et, now=now)
    loaded = await avail.load_inputs(session, plan, Interval(at - DAY, at + 2 * DAY), now=now)
    reasons = engine.explain(
        plan.team, loaded.inputs, plan.rules, at.astimezone(clock.now().tzinfo), now=now
    )
    if host_id:
        reasons = [r for r in reasons if r.get("host_id") in {None, host_id}]
    offered = (
        not reasons and engine.assign(plan.team, loaded.inputs, plan.rules, at, now=now) is not None
    )
    return {"event_type_id": et.id, "start": at, "offered": offered, "reasons": reasons}


@router.post(
    "/availability/query",
    tags=["availability"],
    responses=STD,
    summary="Common free time of several people (coordinators)",
)
async def query(
    body: s.AvailabilityQueryIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.availability:read"))],
    session: TenantDB,
) -> Any:
    who.require_member()
    if not who.can_coordinate():
        raise Problem(403, "forbidden", "Only coordinators can query a team")
    if body.to - body.from_ > timedelta(days=31) or body.to <= body.from_:
        raise Problem(422, "validation-error", "The range is at most 31 days")
    from vaght_api.models.booking import PoolMember

    hosts = {
        h.id: h
        for h in (await session.scalars(select(Host).where(Host.tenant_id == who.tenant_id))).all()
    }
    if set(body.required_hosts) - set(hosts):
        raise Problem(422, "validation-error", "Unknown host")
    if body.event_type_id:
        et = await get(session, EventType, body.event_type_id)
        plan = await avail.plan_for(
            session,
            et,
            duration_min=body.duration_min if body.duration_min in et.durations else None,
        )
    else:
        et = EventType(
            id="evt_query",
            tenant_id=who.tenant_id,
            owner_kind="team",
            slug="query",
            title="query",
            durations=[body.duration_min],
            slot_step_min=15,
            min_notice_min=0,
            window_days=180,
            locations=[],
            questions=[],
            required_host_ids=[],
            pool_any_of=[],
            coordinator_ids=[],
            buffer_before=0,
            buffer_after=0,
            kind="collective",
            status="active",
            version=1,
        )
        specs = []
        for item in body.pools:
            members = (
                await session.scalars(
                    select(PoolMember).where(PoolMember.pool_id == str(item["pool_id"]))
                )
            ).all()
            specs.append(
                engine.PoolSpec(
                    str(item["pool_id"]),
                    tuple(engine.PoolMember(m.host_id, m.weight, m.priority) for m in members),
                    int(item.get("min", 1)),
                )
            )
        team = engine.Team(tuple(body.required_hosts), tuple(specs))
        plan = avail.Plan(
            et,
            team,
            {h: hosts[h] for h in team.host_ids if h in hosts},
            engine.Rules(body.duration_min, 15, 0, 0, 0, 180),
        )
    now = clock.now()
    slots, loaded = await avail.compute(session, plan, Interval(body.from_, body.to), now=now)
    zone_name = body.tz if is_zone(body.tz) else "Asia/Tehran"
    return {
        "stale": loaded.stale,
        "tz": zone_name,
        "slots": [
            {
                "start": sl.start,
                "end": sl.end,
                "hosts": [
                    {
                        "host_id": h,
                        "display_name": hosts[h].display_name,
                        "local": sl.start.astimezone(zone(loaded.inputs[h].tz)).strftime("%H:%M"),
                    }
                    for h in sl.hosts
                ],
                "score": sl.score,
            }
            for sl in slots[:500]
        ],
        "shown": f"{min(len(slots), 500)} of {len(slots)}",
        "more_from": slots[500].start if len(slots) > 500 else None,
    }


@router.get(
    "/org/members",
    tags=["team"],
    responses=STD,
    summary="Members of the organisation and whether their calendars are ready (no events)",
)
async def org_members(
    who: Annotated[Access, Depends(access("vaght.event_types:read"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    who.require_member()
    if not who.can_coordinate():
        raise Problem(403, "forbidden", "Only coordinators can list members")
    members = await platform.org_members(who.tenant_id)
    hosts = {
        h.user_id: h
        for h in (await session.scalars(select(Host).where(Host.tenant_id == who.tenant_id))).all()
    }
    ready: dict[str, int] = {}
    for link in (
        await session.scalars(
            select(CalendarLink).where(
                CalendarLink.tenant_id == who.tenant_id,
                CalendarLink.status == "active",
                CalendarLink.provider != "internal",
                CalendarLink.check_conflicts.is_(True),
            )
        )
    ).all():
        ready[link.host_id] = ready.get(link.host_id, 0) + 1
    return {
        "items": [
            {
                "user_id": m.user_id,
                "name": m.name,
                "role": m.role,
                "host_id": hosts[m.user_id].id if m.user_id in hosts else None,
                "username": hosts[m.user_id].username if m.user_id in hosts else None,
                "time_zone": hosts[m.user_id].time_zone if m.user_id in hosts else None,
                "calendar_ready": bool(hosts.get(m.user_id) and ready.get(hosts[m.user_id].id)),
            }
            for m in members
        ]
    }


_ = (MIN, close_notice, Page)
