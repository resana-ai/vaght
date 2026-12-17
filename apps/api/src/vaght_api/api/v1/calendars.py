"""Calendars of the host: connect through Core's integrations hub, roles, status, private feed."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import Range

from vaght_api import clock
from vaght_api.access import Access, access
from vaght_api.deps import PlatformDep, TenantDB
from vaght_api.domain.tokens import hash_token, new_token
from vaght_api.errors import Problem, problem_responses
from vaght_api.ids import new_id
from vaght_api.models.hosting import (
    BusyInterval,
    CalendarFeed,
    CalendarLink,
    Host,
    TestCalendarEvent,
)
from vaght_api.problems import not_found
from vaght_api.schemas import host as s
from vaght_api.services import plans
from vaght_api.services.calendars import (
    CalendarGateway,
    mark_revoked,
    provider_enabled,
    refresh_busy,
)
from vaght_api.services.common import get
from vaght_api.services.events import audit
from vaght_api.settings import get_settings

router = APIRouter()
STD = problem_responses(401, 403, 404, 409, 422)

GOOGLE_FREEBUSY = "https://www.googleapis.com/auth/calendar.freebusy"
GOOGLE_EVENTS = "https://www.googleapis.com/auth/calendar.events.owned"

PROVIDERS = {
    "resana": {
        "name_fa": "تقویم رسانا",
        "name_en": "Resana calendar",
        "access_fa": "فقط می‌بینیم چه ساعت‌هایی پر است (جلسه‌های رسانا و مرخصی‌هایتان)؛ عنوان و جزئیات را هیچ‌وقت نمی‌خوانیم. رزروها هم در همین تقویم ثبت می‌شوند.",
        "access_en": "We read only when you are busy (events other Resana products made and your time off), never titles or details. Bookings are written to it as events.",
    },
    "google": {
        "name_fa": "تقویم گوگل",
        "name_en": "Google Calendar",
        "access_fa": "فقط ساعت‌های پر تقویم اصلی‌تان را می‌بینیم. اگر اجازه بدهید، رزروها را با لینک گوگل میت ثبت می‌کنیم و فقط چیزی را حذف می‌کنیم که خودمان ساخته‌ایم.",
        "access_en": "Vaght reads busy times on your primary calendar. With your permission it can add bookings with Google Meet and remove events it created.",
    },
    "microsoft": {
        "name_fa": "مایکروسافت (اوت‌لوک)",
        "name_en": "Microsoft Outlook",
        "access_fa": "فقط ساعت‌های پر را می‌بینیم؛ رزروها فقط اگر خودتان اجازه بدهید ثبت می‌شوند.",
        "access_en": "Free/busy (getSchedule); writing only with explicit permission.",
    },
    "caldav": {
        "name_fa": "CalDAV (iCloud، نکست‌کلود، فست‌میل…)",
        "name_en": "CalDAV (iCloud, Nextcloud, Fastmail…)",
        "access_fa": "فقط ساعت‌های پر را می‌بینیم، با رمزی که در آن سرویس مخصوص برنامه‌ها می‌سازید.",
        "access_en": "Free-busy query only, with an app-specific password.",
    },
    "fake": {
        "name_fa": "تقویم آزمایشی",
        "name_en": "Test calendar",
        "access_fa": "تقویمی فقط برای آزمایش.",
        "access_en": "A local CalDAV-like calendar for testing.",
    },
}


def check_result(link: CalendarLink) -> str:
    """A saved grant can outlive its last successful availability check."""
    if link.status == "revoked":
        return "reconnect"
    if link.last_error or link.status == "error":
        return "failed"
    if link.status == "pending":
        return "consent"
    return "passed" if link.last_synced_at else "untested"


def link_out(link: CalendarLink) -> dict[str, Any]:
    return {
        "id": link.id,
        "provider": link.provider,
        "label": link.label,
        "calendar_ref": link.calendar_ref,
        "connection_id": link.connection_id,
        "check_conflicts": link.check_conflicts,
        "write_target": link.write_target,
        "pending_write_target": link.pending_write_target,
        "scope_level": link.scope_level,
        "status": link.status,
        "check_result": check_result(link),
        "last_synced_at": link.last_synced_at,
        "last_error": link.last_error,
        "error_since": link.error_since,
        "created_at": link.created_at,
    }


def gateway_of(request: Request) -> CalendarGateway:
    gateway: CalendarGateway = request.app.state.gateway
    return gateway


@router.get(
    "/calendars/providers",
    tags=["calendars"],
    responses=STD,
    summary="What can be connected, and what each connection may see (plain language)",
)
async def providers(who: Annotated[Access, Depends(access("vaght.calendars:write"))]) -> Any:
    settings = get_settings()
    return {
        "items": [
            {
                "provider": p,
                **info,
                "available": provider_enabled(settings, p),
                "note": None
                if provider_enabled(settings, p)
                else "Core's integrations hub does not offer this provider yet",
            }
            for p, info in PROVIDERS.items()
        ]
    }


@router.get("/calendars", tags=["calendars"], responses=STD)
async def list_calendars(
    who: Annotated[Access, Depends(access("vaght.calendars:write"))], session: TenantDB
) -> Any:
    host = who.require_host()
    rows = (
        await session.scalars(
            select(CalendarLink)
            .where(CalendarLink.host_id == host.id, CalendarLink.status != "revoked")
            .order_by(CalendarLink.created_at)
        )
    ).all()
    result: dict[str, Any] = {"items": [link_out(r) for r in rows]}
    # Retain a recovery hint when Core withdraws access. Never list revoked links as usable
    # or expose their connection IDs. A deliberate disconnect must suppress the old hint.
    if not any(link.provider == "google" for link in rows):
        previous = await session.scalar(
            select(CalendarLink)
            .where(
                CalendarLink.host_id == host.id,
                CalendarLink.provider == "google",
                CalendarLink.status == "revoked",
            )
            .order_by(CalendarLink.revoked_at.desc(), CalendarLink.created_at.desc())
            .limit(1)
        )
        if previous and previous.last_error in {"connection_missing", "connection_revoked"}:
            result["google_reconnect"] = {
                "label": previous.label,
                "last_synced_at": previous.last_synced_at,
            }
    return result


@router.post(
    "/calendars",
    status_code=201,
    tags=["calendars"],
    responses=STD,
    summary="Connect a calendar (the person's own, never another member's)",
    description=(
        "Google starts a personal OAuth grant in Core. Use primary, scope_level=events and "
        "write_target=true for Google Meet. A pending response contains authorize_url. After "
        "returning from Core, POST /v1/calendars/{link_id}/resync to verify the grant."
    ),
)
async def connect(
    body: s.CalendarConnectIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.calendars:write", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    host = who.require_host()
    settings = get_settings()
    if body.provider == "internal":
        raise Problem(409, "conflict", "The Vaght calendar is always connected")
    if not provider_enabled(settings, body.provider):
        raise Problem(
            409,
            "integration-unavailable",
            "This calendar cannot be connected",
            detail=f"{body.provider} is not offered by Core's integrations hub yet",
        )
    if body.provider == "google":
        if body.connection_id is not None or body.calendar_ref != "primary":
            raise Problem(422, "validation-error", "Connect your primary calendar through Core")
        if body.write_target and body.scope_level != "events":
            raise Problem(422, "validation-error", "Writing events requires explicit consent")
        origin = str(settings.web_url).rstrip("/")
        return_to = body.return_to or f"{origin}/app/calendars"
        if return_to not in {f"{origin}{prefix}/app/calendars" for prefix in ("", "/en", "/fa")}:
            raise Problem(422, "validation-error", "Return to the Vaght calendars page")
    await plans.ensure_calendar_slot(session, platform, host)
    now = clock.now()
    link = CalendarLink(
        id=new_id("cal"),
        tenant_id=who.tenant_id,
        host_id=host.id,
        provider=body.provider,
        label=body.label or PROVIDERS[body.provider]["name_fa"],
        calendar_ref=body.calendar_ref,
        scope_level=body.scope_level,
        check_conflicts=True,
        write_target=False,
        status="active",
        created_at=now,
        updated_at=now,
    )
    out: dict[str, Any] = {}
    if body.provider == "fake":
        link.last_synced_at = now
    elif body.provider == "resana":
        link.calendar_ref = str(host.user_id)  # nothing to authorise: it is the person's own
        link.last_synced_at = now
    elif body.provider == "google":
        started = await platform.hub_connect(
            org_id=who.tenant_id,
            user_token=who.principal.token,
            provider="google",
            scopes=[GOOGLE_FREEBUSY] + ([GOOGLE_EVENTS] if body.scope_level == "events" else []),
            return_to=return_to,
        )
        link.connection_id = started["id"]
        link.status = "pending"
        link.pending_write_target = body.write_target
        out["authorize_url"] = started["authorize_url"]
    else:
        connection_id = body.connection_id
        if connection_id is None:
            scopes = [GOOGLE_FREEBUSY] + (
                [GOOGLE_EVENTS] if body.scope_level == "events" or body.write_target else []
            )
            started = await platform.hub_connect(
                org_id=who.tenant_id,
                user_token=who.principal.token,
                provider=body.provider,
                scopes=scopes,
                return_to=body.return_to,
            )
            connection_id = str(started.get("id") or "")
            out["authorize_url"] = started.get("authorize_url")
            link.status = "pending"
        link.connection_id = connection_id
    session.add(link)
    await session.flush()
    if body.write_target and link.status == "active":
        await _make_write_target(session, link)
    if link.status == "active":
        await refresh_busy(session, gateway_of(request), settings, link, host, now=now)
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        who.principal,
        tenant_id=who.tenant_id,
        action="calendar.connected",
        target=link.id,
        details={"provider": link.provider, "scope_level": link.scope_level},
    )
    return {**link_out(link), **out}


async def _make_write_target(session: TenantDB, link: CalendarLink) -> None:
    await session.execute(
        update(CalendarLink)
        .where(
            CalendarLink.host_id == link.host_id,
            CalendarLink.id != link.id,
            CalendarLink.write_target.is_(True),
        )
        .values(write_target=False)
    )
    await session.flush()
    link.write_target = True


async def _own_link(session: TenantDB, who: Access, link_id: str) -> tuple[CalendarLink, Host]:
    host = who.require_host()
    link = await get(session, CalendarLink, link_id, lock=True)
    if link.host_id != host.id:  # nobody, not even an admin, reaches another member's calendar
        raise not_found()
    return link, host


@router.patch("/calendars/{link_id}", tags=["calendars"], responses=STD)
async def patch_calendar(
    link_id: str,
    body: s.CalendarPatch,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.calendars:write", human=True))],
    session: TenantDB,
) -> Any:
    link, _ = await _own_link(session, who, link_id)
    changes = body.model_dump(exclude_unset=True)
    if link.status == "revoked":
        raise Problem(409, "invalid-transition", "The connection was revoked")
    if link.provider == "google":
        if changes.get("scope_level") not in (None, link.scope_level):
            raise Problem(409, "calendar-authorization", "Reconnect through Core to change scopes")
        if changes.get("write_target") and (
            link.status != "active" or link.scope_level != "events"
        ):
            raise Problem(409, "calendar-authorization", "Authorize Google event access first")
        if changes.get("write_target") is False:
            link.pending_write_target = False
    if changes.get("write_target") is True:
        if link.provider == "internal":
            raise Problem(409, "conflict", "The internal calendar has no external events to write")
        await _make_write_target(session, link)
    elif "write_target" in changes:
        link.write_target = False
    for key in ("check_conflicts", "scope_level", "label"):
        if key in changes and changes[key] is not None:
            setattr(link, key, changes[key])
    if link.provider == "internal":
        link.check_conflicts = True  # the internal calendar is always a source of busy time
    request.app.state.slot_cache.invalidate()
    return link_out(link)


@router.delete("/calendars/{link_id}", status_code=204, tags=["calendars"], responses=STD)
async def disconnect(
    link_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.calendars:write", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Response:
    link, _ = await _own_link(session, who, link_id)
    if link.provider == "internal":
        raise Problem(409, "conflict", "The internal calendar cannot be disconnected")
    if link.provider == "google" and link.connection_id and link.status != "revoked":
        await platform.hub_disconnect(
            org_id=who.tenant_id, user_token=who.principal.token, connection_id=link.connection_id
        )
    link.pending_write_target = False
    link.last_error = None
    link.status = "revoked"
    link.revoked_at = clock.now()
    link.write_target = False
    await session.execute(delete(BusyInterval).where(BusyInterval.calendar_link_id == link.id))
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        who.principal,
        tenant_id=who.tenant_id,
        action="calendar.disconnected",
        target=link.id,
    )
    return Response(status_code=204)


@router.get(
    "/calendars/{link_id}/status",
    tags=["calendars"],
    responses=STD,
    summary="Last sync, how fresh the busy cache is, errors: never an event",
)
async def calendar_status(
    link_id: str,
    who: Annotated[Access, Depends(access("vaght.calendars:write"))],
    session: TenantDB,
) -> Any:
    link, _ = await _own_link(session, who, link_id)
    now = clock.now()
    age = (now - link.last_synced_at).total_seconds() if link.last_synced_at else None
    return {
        **await _checked_link(session, link),
        "age_seconds": age,
        "next_poll_at": link.next_poll_at,
        "failures": link.failures,
    }


async def _checked_link(session: TenantDB, link: CalendarLink) -> dict[str, Any]:
    count = await session.scalar(
        select(func.count())
        .select_from(BusyInterval)
        .where(BusyInterval.calendar_link_id == link.id)
    )
    return {**link_out(link), "busy_periods": count or 0}


@router.post(
    "/calendars/{link_id}/resync",
    tags=["calendars"],
    responses=STD,
    summary="Verify pending personal consent and refresh calendar availability",
)
async def resync(
    link_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.calendars:write", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    link, host = await _own_link(session, who, link_id)
    if link.status == "revoked":
        raise Problem(409, "invalid-transition", "The connection was revoked")
    if link.provider == "google":
        if not get_settings().google_calendar:
            raise Problem(409, "integration-unavailable", "Google Calendar is disabled")
        accounts = await platform.hub_connections(who.tenant_id, user_token=who.principal.token)
        account = next(
            (
                c
                for c in accounts
                if c.provider == "google"
                and c.personal
                and c.user_id == host.user_id
                and c.id == link.connection_id
            ),
            None,
        )
        if account is None or account.status in {"revoked", "expired", "denied"}:
            await mark_revoked(session, link, "connection_missing")
            request.app.state.slot_cache.invalidate()
            return {**link_out(link), "busy_periods": 0}
        if account.status == "pending" and link.status == "pending":
            return {**link_out(link), "busy_periods": 0}
        if account.status != "active" or not account.scope_level:
            # An indeterminate hub response cannot revoke a known grant or authorize a write.
            link.last_error = "calendar_check_unavailable"
            return await _checked_link(session, link)
        if account.scope_level != link.scope_level:
            if link.status == "pending":
                raise Problem(409, "calendar-authorization", "Calendar permissions do not match")
            await mark_revoked(session, link, "connection_missing")
            request.app.state.slot_cache.invalidate()
            return {**link_out(link), "busy_periods": 0}
    elif link.status == "pending":
        link.status = "active"
    n = await refresh_busy(session, gateway_of(request), get_settings(), link, host)
    if link.last_error:
        # refresh_busy intentionally retains cached intervals after a temporary outage.
        request.app.state.slot_cache.invalidate()
        return await _checked_link(session, link)
    if link.status == "active" and link.pending_write_target:
        await _make_write_target(session, link)
        link.pending_write_target = False
    request.app.state.slot_cache.invalidate()
    return {**link_out(link), "busy_periods": n}


# --- the private ICS feed ----------------------------------------------------------------------------


@router.get("/calendar-feeds", tags=["calendars"], responses=STD)
async def list_feeds(
    who: Annotated[Access, Depends(access("vaght.calendars:write"))], session: TenantDB
) -> Any:
    host = who.require_host()
    rows = (
        await session.scalars(
            select(CalendarFeed).where(
                CalendarFeed.host_id == host.id, CalendarFeed.revoked_at.is_(None)
            )
        )
    ).all()
    return {
        "items": [
            {"id": r.id, "created_at": r.created_at, "last_read_at": r.last_read_at} for r in rows
        ]
    }


@router.post(
    "/calendar-feeds",
    status_code=201,
    tags=["calendars"],
    responses=STD,
    summary="Create a private ICS URL (shown once; revoke to replace)",
)
async def create_feed(
    who: Annotated[Access, Depends(access("vaght.calendars:write", human=True))], session: TenantDB
) -> Any:
    host = who.require_host()
    secret = new_token(32)
    now = clock.now()
    feed = CalendarFeed(
        id=new_id("fed"),
        tenant_id=who.tenant_id,
        host_id=host.id,
        secret_hash=hash_token(secret),
        created_at=now,
        updated_at=now,
    )
    session.add(feed)
    base = str(get_settings().public_url).rstrip("/")
    return {
        "id": feed.id,
        "url": f"{base}/api/v1/feeds/{secret}.ics",
        "webcal_url": f"webcal://{base.split('://', 1)[-1]}/api/v1/feeds/{secret}.ics",
    }


@router.delete("/calendar-feeds/{feed_id}", status_code=204, tags=["calendars"], responses=STD)
async def revoke_feed(
    feed_id: str,
    who: Annotated[Access, Depends(access("vaght.calendars:write", human=True))],
    session: TenantDB,
) -> Response:
    host = who.require_host()
    feed = await get(session, CalendarFeed, feed_id)
    if feed.host_id != host.id:
        raise not_found()
    feed.revoked_at = clock.now()
    return Response(status_code=204)


# --- local test calendar (a CalDAV stand-in; only when VAGHT_TEST_CALENDAR is on) ------------------------


@router.post(
    "/dev/test-calendar/{link_id}/events", status_code=201, tags=["dev"], include_in_schema=False
)
async def dev_add_event(
    link_id: str,
    body: dict[str, Any],
    request: Request,
    who: Annotated[Access, Depends(access("vaght.calendars:write"))],
    session: TenantDB,
) -> Any:
    """What a person does in their own calendar app: put a meeting in it."""
    if not get_settings().test_calendar:
        raise not_found()
    link, _ = await _own_link(session, who, link_id)
    if link.provider != "fake":
        raise Problem(409, "conflict", "Not a test calendar")
    start = datetime.fromisoformat(str(body["start"]).replace("Z", "+00:00"))
    end = datetime.fromisoformat(str(body["end"]).replace("Z", "+00:00"))
    event = TestCalendarEvent(
        id=new_id("tst"),
        tenant_id=who.tenant_id,
        calendar_link_id=link.id,
        during=Range(start, end),
        summary=str(body.get("summary", "جلسه"))[:200],
        created_by="external",
    )
    session.add(event)
    return {"id": event.id}


@router.get("/dev/test-calendar/{link_id}/events", tags=["dev"], include_in_schema=False)
async def dev_list_events(
    link_id: str,
    who: Annotated[Access, Depends(access("vaght.calendars:write"))],
    session: TenantDB,
) -> Any:
    if not get_settings().test_calendar:
        raise not_found()
    link, _ = await _own_link(session, who, link_id)
    rows = (
        await session.scalars(
            select(TestCalendarEvent).where(TestCalendarEvent.calendar_link_id == link.id)
        )
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "start": r.during.lower,
                "end": r.during.upper,
                "summary": r.summary,
                "created_by": r.created_by,
            }
            for r in rows
        ]
    }


@router.delete(
    "/dev/test-calendar/{link_id}/events/{event_id}",
    status_code=204,
    tags=["dev"],
    include_in_schema=False,
)
async def dev_delete_event(
    link_id: str,
    event_id: str,
    who: Annotated[Access, Depends(access("vaght.calendars:write"))],
    session: TenantDB,
) -> Response:
    if not get_settings().test_calendar:
        raise not_found()
    await _own_link(session, who, link_id)
    row = await session.get(TestCalendarEvent, event_id)
    if row is not None:
        await session.delete(row)
    return Response(status_code=204)
