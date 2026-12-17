"""Public routes: booking pages, free times, bookings by token, one-time links, holidays.

No sign-in. Every route has hard rate limits keyed by device (cookie) as well as address, because
mobile operators put thousands of phones behind one IP (spec §3). A guest never learns *why* a
time is missing, and location details appear only after the booking is confirmed.
"""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy import func, select, tuple_

from vaght_api import clock
from vaght_api.deps import PlatformDep, PublicDB
from vaght_api.domain import ics
from vaght_api.domain import slots as engine
from vaght_api.domain.display import default_calendar, jalali_iso, when_text
from vaght_api.domain.meetings import PRIVATE_LOCATIONS, visible_detail
from vaght_api.domain.statuses import ACTIVE
from vaght_api.domain.tokens import hash_token, keyed_hash
from vaght_api.domain.tz import MIN, Interval, zone
from vaght_api.domain.usernames import validate as validate_username
from vaght_api.errors import Problem, problem_responses
from vaght_api.idempotency import IdempotentRoute
from vaght_api.models.booking import (
    Booking,
    EventType,
    Guest,
    Hold,
    LinkPreference,
    OtpChallenge,
    SchedulingLink,
)
from vaght_api.models.hosting import CalendarFeed, Host, UsernameHistory
from vaght_api.models.ops import AbuseReport, EmbedConfig, HolidaySet, SuddenClosure
from vaght_api.pagination import Cursor, Limit, decode_cursor, encode_cursor
from vaght_api.problems import not_found
from vaght_api.ratelimit import check
from vaght_api.schemas.public import (
    AbuseIn,
    BookingIn,
    CancelIn,
    OtpIn,
    OtpVerifyIn,
    PreferencesIn,
    RescheduleIn,
    SelectIn,
)
from vaght_api.security import Principal, current_principal
from vaght_api.services import abuse, bookings, links, otp, plans
from vaght_api.services import availability as avail
from vaght_api.services import public as pub
from vaght_api.services.common import bind_tenant, find_across_tenants, unseal
from vaght_api.settings import get_settings

router = APIRouter(prefix="/public", tags=["public"], route_class=IdempotentRoute)
open_router = APIRouter(tags=["public"])
STD = problem_responses(404, 409, 422, 429)


def _deps(request: Request) -> bookings.Deps:
    state = request.app.state
    return bookings.Deps(get_settings(), state.platform, state.gateway, state.reservations)


async def _limit(request: Request, response: Response, category: str = "public_read") -> str:
    device = abuse.device_hash(request)
    await check(request, response, category, device)
    return device


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# --- pages ---------------------------------------------------------------------------------------


@router.get(
    "/embeds/{embed_id}",
    responses=STD,
    summary="What an embed shows (host page or one event type) and where it may be shown",
)
async def embed_config(
    embed_id: str, request: Request, response: Response, session: PublicDB
) -> Any:
    """The widget on a host's own site reads this: which page, the look, the allowed origins (the
    web app turns them into ``frame-ancestors``). Nothing personal."""
    await _limit(request, response)
    emb = await find_across_tenants(session, select(EmbedConfig).where(EmbedConfig.id == embed_id))
    if emb is None:
        raise not_found()
    await bind_tenant(session, emb.tenant_id)
    host = await session.get(Host, emb.host_id) if emb.host_id else None
    if host is None or host.status != "active":
        raise not_found()
    slug = None
    if emb.target_kind == "event_type" and emb.event_type_id:
        et = await session.get(EventType, emb.event_type_id)
        if et is None or et.status == "archived":
            raise not_found()
        slug = et.slug
    ent = await plans.entitlements(request.app.state.platform, emb.tenant_id)
    return {
        "id": emb.id,
        "username": host.username,
        "event_slug": slug,
        "theme": emb.theme,
        "hide_header": emb.hide_header,
        "allowed_origins": emb.allowed_origins,
        "badge": not plans.allows_flag(ent, "embed_unbranded"),  # "با وقت" on the free plan
    }


@router.get("/pages/{username}", responses=STD, summary="A host's page and its active event types")
async def page(username: str, request: Request, response: Response, session: PublicDB) -> Any:
    await _limit(request, response)
    host = await pub.host_by_username(session, username)
    if host is None:
        former = await find_across_tenants(
            session,
            select(UsernameHistory).where(
                func.lower(UsernameHistory.old_username) == username.lower(),
                UsernameHistory.redirect_until > clock.now(),
            ),
        )
        if former is not None and former.host_id:
            current = await find_across_tenants(
                session, select(Host).where(Host.id == former.host_id)
            )
            if current is not None:
                return RedirectResponse(f"/v1/public/pages/{current.username}", status_code=301)
        raise not_found()
    if host.status != "active":
        raise not_found()
    types = (
        await session.scalars(
            select(EventType)
            .where(
                EventType.host_id == host.id,
                EventType.status == "active",
                EventType.owner_kind == "host",
            )
            .order_by(EventType.created_at)
        )
    ).all()
    return {
        "host": {
            "id": host.id,
            "username": host.username,
            "display_name": host.display_name,
            "headline": host.headline,
            "time_zone": host.time_zone,
            "locale": host.locale,
            "calendar_system": host.calendar_system,
        },
        "event_types": [pub.event_type_public(t, host) for t in types],
    }


@router.get("/pages/{username}/event-types/{slug}", responses=STD)
async def page_event_type(
    username: str, slug: str, request: Request, response: Response, session: PublicDB
) -> Any:
    """A direct link may open a ``hidden`` event type; ``archived`` never opens."""
    await _limit(request, response)
    host = await pub.host_by_username(session, username)
    if host is None or host.status != "active":
        raise not_found()
    et = await session.scalar(
        select(EventType).where(
            EventType.host_id == host.id,
            func.lower(EventType.slug) == slug.lower(),
            EventType.status != "archived",
        )
    )
    if et is None:
        raise not_found()
    return pub.event_type_public(et, host)


@router.get("/teams/{org_slug}", responses=STD, summary="A team's page")
async def team_page(org_slug: str, request: Request, response: Response, session: PublicDB) -> Any:
    await _limit(request, response)
    org = await pub.org_by_slug(session, org_slug)
    if org is None:
        raise not_found()
    types = (
        await session.scalars(
            select(EventType)
            .where(
                EventType.tenant_id == org.tenant_id,
                EventType.owner_kind == "team",
                EventType.status == "active",
            )
            .order_by(EventType.created_at)
        )
    ).all()
    out: dict[str, Any] = {
        "team": {"slug": org.slug, "display_name": org.display_name},
        "event_types": [pub.event_type_public(t, None) for t in types],
    }
    if org.show_members:
        hosts = (
            await session.scalars(
                select(Host).where(Host.tenant_id == org.tenant_id, Host.status == "active")
            )
        ).all()
        out["members"] = [{"display_name": h.display_name, "username": h.username} for h in hosts]
    return out


@router.get("/teams/{org_slug}/event-types/{slug}", responses=STD)
async def team_event_type(
    org_slug: str, slug: str, request: Request, response: Response, session: PublicDB
) -> Any:
    await _limit(request, response)
    org = await pub.org_by_slug(session, org_slug)
    if org is None:
        raise not_found()
    et = await session.scalar(
        select(EventType).where(
            EventType.tenant_id == org.tenant_id,
            EventType.owner_kind == "team",
            func.lower(EventType.slug) == slug.lower(),
            EventType.status != "archived",
        )
    )
    if et is None:
        raise not_found()
    return pub.event_type_public(et, None)


@router.get("/event-types/{event_type_id}", responses=STD)
async def event_type(
    event_type_id: str, request: Request, response: Response, session: PublicDB
) -> Any:
    await _limit(request, response)
    et = await pub.event_type_by_id(session, event_type_id)
    host = await session.get(Host, et.host_id) if et.host_id else None
    return pub.event_type_public(et, host)


# --- free times -------------------------------------------------------------------------------


@router.get(
    "/event-types/{event_type_id}/days", responses=STD, summary="Days of a month with free times"
)
async def days(
    event_type_id: str,
    request: Request,
    response: Response,
    session: PublicDB,
    month: Annotated[str, Query(description="2026-10 (gregorian) or 1405-07 (jalali)")],
    tz: str | None = None,
    cal: Annotated[str, Query(pattern="^(jalali|gregorian)$")] = "gregorian",
    duration_min: int | None = None,
    link: str | None = None,
) -> Any:
    device = await _limit(request, response)
    zone_name = pub.tz_or_default(tz)
    et = await pub.event_type_by_id(session, event_type_id)
    first, last = pub.month_days(cal, month)
    chosen_link = await links.by_token(session, link) if link else None
    out, _, _ = await pub.offered(
        session,
        et,
        first=first,
        last=last,
        tz=zone_name,
        duration_min=duration_min,
        link=chosen_link,
        store=request.app.state.reservations,
        device=device,
    )
    result = [
        {
            "date": d.day.isoformat(),
            "date_jalali": jalali_iso(d.day),
            "slots": len(d.slots),
            "holiday": d.label,
        }
        for d in out
    ]
    nxt = None
    if not any(d.slots for d in out):  # "first free time: …" when the month is empty
        later, _, _ = await pub.offered(
            session,
            et,
            first=last + timedelta(days=1),
            last=last + timedelta(days=44),
            tz=zone_name,
            duration_min=duration_min,
            link=chosen_link,
            store=request.app.state.reservations,
            device=device,
        )
        first_free = next((s for d in later for s in d.slots), None)
        nxt = _iso(first_free.start) if first_free else None
    return {
        "event_type_id": et.id,
        "tz": zone_name,
        "cal": cal,
        "days": result,
        "next_available": nxt,
    }


@router.get(
    "/event-types/{event_type_id}/slots",
    responses=STD,
    summary="Free times in the guest's zone and calendar",
)
async def slots(
    event_type_id: str,
    request: Request,
    response: Response,
    session: PublicDB,
    from_: Annotated[date, Query(alias="from")],
    to: date,
    tz: str | None = None,
    cal: Annotated[str, Query(pattern="^(jalali|gregorian)$")] = "gregorian",
    duration_min: int | None = None,
    link: str | None = None,
) -> Any:
    device = await _limit(request, response, "public_slots")
    zone_name = pub.tz_or_default(tz)
    et = await pub.event_type_by_id(session, event_type_id)
    chosen_link = await links.by_token(session, link) if link else None
    cache = request.app.state.slot_cache
    key = (et.id, et.version, from_, to, zone_name, duration_min, link, device if link else None)
    cached = cache.get(key)
    if cached is not None:
        return cached
    out, plan, loaded = await pub.offered(
        session,
        et,
        first=from_,
        last=to,
        tz=zone_name,
        duration_min=duration_min,
        link=chosen_link,
        store=request.app.state.reservations,
        device=device,
    )
    host_tz = next(iter(loaded.inputs.values())).tz if loaded.inputs else zone_name
    body = {
        "event_type_id": et.id,
        "duration_min": plan.rules.duration_min,
        "tz": zone_name,
        "cal": cal,
        "host_time_zone": host_tz,
        "stale": loaded.stale,
        "days": [
            {
                "date": d.day.isoformat(),
                "date_jalali": jalali_iso(d.day),
                "holiday": d.label,
                "slots": [pub.slot_out(s, zone_name, host_tz) for s in d.slots],
            }
            for d in out
            if d.slots or d.label
        ],
    }
    cache.put(key, body)
    return body


@router.post(
    "/slot-reservations",
    status_code=201,
    responses=STD,
    summary="Hold a time while the form is filled in",
)
async def reserve(
    request: Request, response: Response, session: PublicDB, payload: dict[str, Any]
) -> Any:
    device = await _limit(request, response, "public_write")
    et = await pub.event_type_by_id(session, str(payload.get("event_type_id", "")))
    try:
        start = datetime.fromisoformat(str(payload["start"]).replace("Z", "+00:00")).astimezone(UTC)
    except (KeyError, ValueError) as exc:
        raise Problem(422, "validation-error", "start is required") from exc
    duration = int(payload["duration_min"]) if payload.get("duration_min") else et.durations[0]
    link = (
        await links.by_token(session, str(payload["link_token"]))
        if payload.get("link_token")
        else None
    )
    deps = _deps(request)
    plan = await avail.plan_for(session, et, duration_min=duration, link=link)
    held = await deps.reservations.active(plan.host_ids, exclude_device=device)
    loaded = await avail.load_inputs(
        session,
        plan,
        Interval(start - timedelta(days=1), start + timedelta(days=1)),
        own_link_id=link.id if link else None,
        reservations=held,
    )
    chosen = engine.assign(plan.team, loaded.inputs, plan.rules, start, now=clock.now())
    if chosen is None:
        problem = bookings.classify(plan, loaded, start, clock.now())
        if problem.slug in {"slot-unavailable", "cap-reached", "outside-booking-window"}:
            choices = await bookings.alternatives(
                session, plan, start, own_link_id=link.id if link else None, reservations=held
            )
            problem.extra["alternatives"] = [{"start": _iso(s)} for s in choices]
        raise problem
    ttl = 900 if et.price else 300
    reservation = await deps.reservations.reserve(
        event_type_id=et.id,
        host_ids=chosen,
        start=start,
        end=start + duration * MIN,
        device=device,
        ttl=ttl,
    )
    request.app.state.slot_cache.invalidate()
    return {"id": reservation.id, "start": _iso(start), "expires_in": ttl}


@router.delete("/slot-reservations/{reservation_id}", status_code=204)
async def release(reservation_id: str, request: Request, response: Response) -> Response:
    device = await _limit(request, response, "public_write")
    store = request.app.state.reservations
    item = await store.get(reservation_id)
    if item is not None and item.device == device:
        await store.release(reservation_id)
        request.app.state.slot_cache.invalidate()
    return Response(status_code=204)


# --- one-time phone confirmation ----------------------------------------------------------------


@router.post("/otp", status_code=201, responses=STD, summary="Send a code to the guest's phone")
async def send_code(
    body: OtpIn, request: Request, response: Response, session: PublicDB, platform: PlatformDep
) -> Any:
    await _limit(request, response, "otp")
    et = await pub.event_type_by_id(session, body.event_type_id)
    host_id = et.host_id or (et.required_host_ids[0] if et.required_host_ids else et.id)
    return await otp.send(
        session,
        platform,
        get_settings(),
        tenant_id=et.tenant_id,
        host_id=host_id,
        phone=body.phone,
        email=body.email,
    )


@router.post(
    "/otp/verify",
    responses=STD,
    summary="Check the code; the answer is the token a booking asks for",
)
async def verify_code(
    body: OtpVerifyIn,
    request: Request,
    response: Response,
    session: PublicDB,
    platform: PlatformDep,
) -> Any:
    await _limit(request, response, "otp")
    row = await find_across_tenants(
        session, select(OtpChallenge).where(OtpChallenge.id == body.otp_id)
    )
    if row is None:
        raise Problem(422, "otp-invalid", "Invalid or expired code")
    await bind_tenant(session, row.tenant_id)
    token = await otp.verify(session, platform, otp_id=body.otp_id, code=body.code)
    return {"otp_token": token}


# --- booking --------------------------------------------------------------------------------------


async def _gate(
    request: Request,
    session: PublicDB,
    et: EventType,
    body_phone: str | None,
    otp_token: str | None,
    website: str | None,
    device: str,
) -> None:
    """Honeypot, the proof-of-work challenge after a burst, and the phone code when required."""
    if website:  # a bot filled the hidden field: look like a validation failure, say nothing more
        raise Problem(422, "validation-error", "Invalid input")
    attempts = await request.app.state.limiter.hit(f"book_attempts:{device}", 3600)
    abuse.require_challenge(request, suspicious=attempts > 6)
    if et.require_phone_otp or attempts > 12:
        if not otp_token:
            raise Problem(403, "otp-required", "Confirm your phone with a code")
        if not body_phone:
            raise Problem(422, "validation-error", "A phone number is needed for the code")
        host_id = et.host_id or (et.required_host_ids[0] if et.required_host_ids else et.id)
        await otp.consume(
            session, otp_token=otp_token, tenant_id=et.tenant_id, host_id=host_id, phone=body_phone
        )


def _guest_input(body: Any) -> bookings.GuestInput:
    g = body.guest
    return bookings.GuestInput(
        g.name,
        g.phone,
        g.email,
        pub.tz_or_default(g.time_zone),
        g.locale,
        g.calendar,
        list(g.channels),
    )


def _created_out(request: Request, created: bookings.Created, token: str) -> dict[str, Any]:
    b = created.booking
    host = created.hosts[0]
    locale = created.guest.locale
    detail = visible_detail(b.location_kind, b.status, b.location_detail)
    return {
        "id": b.id,
        "status": b.status,
        "start": _iso(b.start_at),
        "end": _iso(b.end_at),
        "display": pub.display_for(b, host, locale),
        "guest_time_zone": b.guest_time_zone,
        "host_time_zone": host.time_zone,
        "location": {"kind": b.location_kind, **detail},
        "calendar_write": b.calendar_write,
        "manage_url": f"{str(get_settings().web_url).rstrip('/')}/b/{token}",
        "reminders": [_iso(r) for r in created.reminders],
    }


async def _room(deps: bookings.Deps, created: bookings.Created) -> None:
    """The Sohbat room is made while the guest waits (two seconds, one retry); on failure the
    booking stands and the link follows when Sohbat answers (the sync worker retries)."""
    if created.booking.location_kind != "sohbat":
        return
    from vaght_api.services.sohbat import reserve_booking_room

    await reserve_booking_room(
        deps.settings, deps.platform, created.booking, created.event_type, created.hosts[0]
    )


@router.post(
    "/bookings", status_code=201, responses=STD, summary="Book a time (Idempotency-Key supported)"
)
async def create_booking(
    body: BookingIn, request: Request, response: Response, session: PublicDB, platform: PlatformDep
) -> Any:
    device = await _limit(request, response, "public_write")
    et = await pub.event_type_by_id(session, body.event_type_id)
    await _gate(request, session, et, body.guest.phone, body.otp_token, body.website, device)
    deps = _deps(request)
    reservation = None
    if body.slot_reservation_id:
        reservation = await deps.reservations.get(body.slot_reservation_id)
        if (
            reservation is None
            or reservation.device != device
            or reservation.event_type_id != et.id
        ):
            if body.start.tzinfo is None:
                raise Problem(422, "validation-error", "A time zone is required")
            plan = await avail.plan_for(
                session, et, duration_min=body.duration_min or et.durations[0]
            )
            held = await deps.reservations.active(plan.host_ids, exclude_device=device)
            options = await bookings.alternatives(session, plan, body.start, reservations=held)
            raise Problem(
                410,
                "slot-reservation-expired",
                "The temporary hold ended",
                alternatives=[{"start": _iso(s)} for s in options],
            )
    created = await bookings.create(
        session,
        deps,
        event_type=et,
        start=body.start,
        guest=_guest_input(body),
        answers=body.answers,
        duration_min=body.duration_min,
        location_choice=body.location_choice,
        source="embed" if body.embed else "page",
        utm={k[:40]: v[:200] for k, v in list(body.utm.items())[:8]},
        reservation=reservation,
        device=device,
    )
    await _room(deps, created)
    request.app.state.slot_cache.invalidate()
    response.headers["Location"] = f"/v1/public/bookings/{created.manage_token}"
    return _created_out(request, created, created.manage_token)


# --- a booking by its manage token ---------------------------------------------------------------


async def _by_token(
    request: Request, response: Response, session: PublicDB, token: str
) -> tuple[Booking, Guest]:
    await check(request, response, "token", token[:12])
    return await bookings.by_manage_token(session, token)


@router.get(
    "/bookings/{token}",
    responses=STD,
    summary="The guest's own booking page",
    description="A confirmed booking exposes location.url for Jitsi, Zoom and Teams. For managed Zoom and Google Meet wait for calendar_write to change from pending to ok. Rescheduling rotates Jitsi links. Never share the management token with calendar providers.",
)
async def booking_page(token: str, request: Request, response: Response, session: PublicDB) -> Any:
    booking, guest = await _by_token(request, response, session, token)
    view = await pub.booking_view(session, booking, guest)
    # a sudden-closure proposal waits here for the guest to choose (alternatives in UTC)
    from vaght_api.models.ops import ClosureProposal

    proposal = await session.scalar(
        select(ClosureProposal).where(
            ClosureProposal.booking_id == booking.id, ClosureProposal.status == "proposed"
        )
    )
    view["proposal"] = {"alternatives": proposal.alternatives} if proposal else None
    return view


@router.post("/bookings/{token}/reschedule", responses=STD)
async def reschedule(
    token: str, body: RescheduleIn, request: Request, response: Response, session: PublicDB
) -> Any:
    booking, guest = await _by_token(request, response, session, token)
    deps = _deps(request)
    created = await bookings.reschedule(
        session,
        deps,
        booking,
        new_start=body.start,
        by="guest",
        guest_time_zone=pub.tz_or_default(body.time_zone) if body.time_zone else None,
        guest_calendar=body.calendar,
        guest_locale=body.locale,
    )
    await _room(deps, created)
    from vaght_api.models.ops import ClosureProposal

    for p in (
        await session.scalars(
            select(ClosureProposal).where(
                ClosureProposal.booking_id == booking.id, ClosureProposal.status == "proposed"
            )
        )
    ).all():
        p.status = "accepted"
    request.app.state.slot_cache.invalidate()
    return _created_out(
        request, created, unseal(guest.tenant_id, created.guest.manage_token_enc) or token
    )


@router.post("/bookings/{token}/cancel", responses=STD)
async def cancel(
    token: str, body: CancelIn, request: Request, response: Response, session: PublicDB
) -> Any:
    booking, guest = await _by_token(request, response, session, token)
    await bookings.cancel(
        session, _deps(request), booking, by="guest", reason_code=body.reason_code
    )
    request.app.state.slot_cache.invalidate()
    return await pub.booking_view(session, booking, guest)


@router.post("/bookings/{token}/confirm-attendance", responses=STD)
async def confirm_attendance(
    token: str, request: Request, response: Response, session: PublicDB
) -> Any:
    booking, guest = await _by_token(request, response, session, token)
    await bookings.confirm_attendance(session, booking)
    return await pub.booking_view(session, booking, guest)


@router.delete(
    "/bookings/{token}/guest-data",
    status_code=204,
    responses=STD,
    summary="Delete the guest's data (the booking stays for the host as «deleted guest»)",
)
async def delete_guest_data(
    token: str, request: Request, response: Response, session: PublicDB
) -> Response:
    _, guest = await _by_token(request, response, session, token)
    from vaght_api.services.privacy import anonymise_guest

    await anonymise_guest(session, guest, reason="guest_request")
    return Response(status_code=204)


@router.get("/bookings/{token}/ics", responses=STD, response_class=PlainTextResponse)
async def booking_ics(
    token: str, request: Request, response: Response, session: PublicDB
) -> Response:
    booking, _ = await _by_token(request, response, session, token)
    et = await session.get(EventType, booking.event_type_id)
    host = await session.get(Host, booking.host_ids[0])
    detail = visible_detail(booking.location_kind, booking.status, booking.location_detail)
    where = detail.get("url") or detail.get("address") or ""
    status = ics.booking_status(booking.status)
    # An approval or cancellation supersedes a previously downloaded request with this UID.
    revision = {"TENTATIVE": 0, "CONFIRMED": 1, "CANCELLED": 2}[status]
    text = ics.calendar(
        [
            ics.Entry(
                uid=booking.id,
                start=booking.start_at,
                end=booking.end_at,
                summary=f"{et.title if et else ''} — {host.display_name if host else ''}",
                location=str(where) if status == "CONFIRMED" else "",
                status=status,
                sequence=3 * booking.reschedule_count + revision,
            )
        ],
        name="وقت",
        method="PUBLISH",
        now=clock.now(),
    )
    return Response(
        text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{booking.id}.ics"'},
    )


@open_router.get(
    "/me/bookings", tags=["me"], summary="Every booking of the signed-in guest, at every host"
)
async def my_bookings(
    request: Request,
    response: Response,
    session: PublicDB,
    principal: Annotated[Principal, Depends(current_principal)],
    limit: Limit = 20,
    cursor: Cursor = None,
) -> Any:
    await check(request, response, "user_read", principal.sub)
    stmt = select(Guest).where(Guest.resana_user_id == principal.sub)
    if cursor:
        at, row_id = decode_cursor(cursor)
        stmt = stmt.where(tuple_(Guest.created_at, Guest.id) < (at, row_id))
    found = await find_many(
        session, stmt.order_by(Guest.created_at.desc(), Guest.id.desc()).limit(limit + 1)
    )
    rows, more = found[:limit], len(found) > limit
    out = []
    for guest in rows:
        await bind_tenant(session, guest.tenant_id)
        booking = await session.get(Booking, guest.booking_id)
        if booking is None:
            continue
        et = await session.get(EventType, booking.event_type_id)
        host = await session.get(Host, booking.host_ids[0])
        out.append(
            {
                "id": booking.id,
                "status": booking.status,
                "start": _iso(booking.start_at),
                "end": _iso(booking.end_at),
                "event_type_title": et.title if et else "",
                "host_display_name": host.display_name if host else "",
                "display": pub.display_for(booking, host, guest.locale) if host else {},
                "location_kind": booking.location_kind,
            }
        )
    last = rows[-1] if rows else None
    return {
        "items": out,
        "next_cursor": encode_cursor(last.created_at, last.id) if more and last else None,
    }


async def find_many(session: Any, stmt: Any) -> list[Any]:
    from sqlalchemy import text

    await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
    try:
        return list((await session.scalars(stmt)).all())
    finally:
        await session.execute(text("SELECT set_config('app.bypass_rls', 'off', true)"))


# --- one-time links (the candidate) -----------------------------------------------------------------


async def _link_page(
    request: Request, session: PublicDB, link: SchedulingLink, tz: str
) -> dict[str, Any]:
    et = await session.get(EventType, link.event_type_id)
    assert et is not None  # noqa: S101
    held = (
        await session.scalars(
            select(Hold)
            .where(
                Hold.scheduling_link_id == link.id,
                Hold.status == "active",
                Hold.expires_at > clock.now(),
            )
            .order_by(Hold.start_at)
        )
    ).all()
    prefill = links.prefill_of(link)
    plan_host = await session.get(Host, et.host_id) if et.host_id else None
    return {
        "event_type": pub.event_type_public(et, plan_host),
        "expires_at": _iso(link.expires_at),
        "uses_left": link.max_uses - link.uses,
        "prefill": {"name": prefill.get("name")},
        "holds": [
            {
                "id": h.id,
                "start": _iso(h.start_at),
                "end": _iso(h.end_at),
                "expires_at": _iso(h.expires_at),
            }
            for h in held
        ],
        "time_zone": tz,
    }


@router.get(
    "/links/{token}",
    responses=problem_responses(410, 404),
    summary="The candidate's page of a one-time link",
)
async def link_page(
    token: str, request: Request, response: Response, session: PublicDB, tz: str | None = None
) -> Any:
    await check(request, response, "token", token[:12])
    link = await links.by_token(session, token)
    return await _link_page(request, session, link, pub.tz_or_default(tz))


@router.post(
    "/links/{token}/select",
    status_code=201,
    responses=STD,
    summary="Pick a held or panel time: it becomes the booking",
)
async def link_select(
    token: str, body: SelectIn, request: Request, response: Response, session: PublicDB
) -> Any:
    device = await _limit(request, response, "public_write")
    await check(request, response, "token", token[:12])
    link = await links.by_token(session, token, consume=True)
    et = await session.get(EventType, link.event_type_id)
    assert et is not None  # noqa: S101
    await _gate(request, session, et, body.guest.phone, body.otp_token, body.website, device)
    deps = _deps(request)
    created = await bookings.create(
        session,
        deps,
        event_type=et,
        start=body.start,
        guest=_guest_input(body),
        answers=body.answers,
        location_choice=body.location_choice,
        source="link",
        link=link,
        device=device,
    )
    chosen = await session.scalar(
        select(Hold).where(
            Hold.scheduling_link_id == link.id, Hold.start_at == created.booking.start_at
        )
    )
    if chosen is not None:
        chosen.status = "converted"
    await _room(deps, created)
    request.app.state.slot_cache.invalidate()
    return _created_out(request, created, created.manage_token)


@router.post(
    "/links/{token}/preferences",
    status_code=201,
    responses=STD,
    summary="None of these fits: up to three preferred windows",
)
async def link_preferences(
    token: str, body: PreferencesIn, request: Request, response: Response, session: PublicDB
) -> Any:
    await check(request, response, "token", token[:12])
    link = await links.by_token(session, token)
    pref = await links.add_preference(
        session,
        link,
        [{"start": w.start.isoformat(), "end": w.end.isoformat()} for w in body.windows],
    )
    from vaght_api.services.calendars import open_notice

    et = await session.get(EventType, link.event_type_id)
    host_id = (et.host_id if et else None) or (
        link.required_host_ids[0] if link.required_host_ids else None
    )
    if host_id:
        await open_notice(
            session,
            link.tenant_id,
            host_id,
            "link_preference",
            link.id,
            {"link_id": link.id, "preference_id": pref.id},
            "info",
        )
    return {"id": pref.id, "windows": pref.windows}


# --- challenge, abuse reports, holidays and feeds ----------------------------------------------------


@router.get(
    "/challenge", summary="A proof-of-work challenge (asked only after suspicious behaviour)"
)
async def challenge(request: Request) -> Any:
    return abuse.issue_challenge(abuse.device_id(request))


@router.post("/abuse-reports", status_code=201, responses=STD)
async def report_abuse(
    body: AbuseIn, request: Request, response: Response, session: PublicDB
) -> Any:
    device = await _limit(request, response, "public_write")
    from vaght_api.ids import new_id

    row = AbuseReport(
        id=new_id("abr"),
        target_kind=body.target_kind,
        target_id=body.target[:40],
        reason=body.reason,
        reporter_hash=keyed_hash(get_settings().secret_bytes, device),
        created_at=clock.now(),
    )
    session.add(row)
    return {"id": row.id, "status": row.status}


def _holiday_rows(items: list[HolidaySet]) -> list[dict[str, Any]]:
    return [
        {
            "date": d["date"],
            "date_jalali": jalali_iso(date.fromisoformat(d["date"])),
            "title_fa": d["title_fa"],
            "title_en": d.get("title_en", ""),
            "kind": d["kind"],
            "tentative": d.get("tentative", False),
        }
        for s in items
        for d in s.days
    ]


@open_router.get(
    "/holidays",
    tags=["holidays"],
    summary="Official and sudden holidays of a region and Jalali year",
)
async def holidays(
    request: Request,
    response: Response,
    session: PublicDB,
    year: Annotated[int, Query(ge=1300, le=1500)],
    region: str = "IR",
) -> Any:
    await _limit(request, response)
    from vaght_api.domain.holidays import region_matches

    sets = [
        s
        for s in (
            await session.scalars(
                select(HolidaySet).where(HolidaySet.status == "published", HolidaySet.year == year)
            )
        ).all()
        if region_matches(s.region, region)
    ]
    closures = [
        c
        for c in (
            await session.scalars(select(SuddenClosure).where(SuddenClosure.status == "published"))
        ).all()
        if any(region_matches(r, region) for r in c.regions)
    ]
    return {
        "year": year,
        "region": region,
        "version": max((s.version for s in sets), default=None),
        "items": _holiday_rows(sets),
        "sudden": [
            {
                "id": c.id,
                "dates": [d.isoformat() for d in c.dates],
                "regions": c.regions,
                "scopes": c.scopes,
                "cause": c.cause,
                "source_url": c.source_url,
                "announced_at": _iso(c.announced_at),
            }
            for c in closures
        ],
    }


@open_router.get("/sudden-closures", tags=["holidays"])
async def sudden_closures(
    request: Request,
    response: Response,
    session: PublicDB,
    region: str | None = None,
    from_: Annotated[date | None, Query(alias="from")] = None,
) -> Any:
    await _limit(request, response)
    from vaght_api.domain.holidays import region_matches

    rows = (
        await session.scalars(
            select(SuddenClosure)
            .where(SuddenClosure.status == "published")
            .order_by(SuddenClosure.announced_at.desc())
            .limit(200)
        )
    ).all()
    out = [
        c
        for c in rows
        if (region is None or any(region_matches(r, region) for r in c.regions))
        and (from_ is None or max(c.dates) >= from_)
    ]
    return {
        "items": [
            {
                "id": c.id,
                "dates": [d.isoformat() for d in c.dates],
                "regions": c.regions,
                "scopes": c.scopes,
                "cause": c.cause,
                "source_url": c.source_url,
                "announced_at": _iso(c.announced_at),
            }
            for c in out
        ]
    }


@open_router.get(
    "/holidays/{year}/{region}.ics",
    tags=["holidays"],
    response_class=PlainTextResponse,
    summary="ICS feed of a region's holidays",
)
async def holidays_ics(
    year: int, region: str, request: Request, response: Response, session: PublicDB
) -> Response:
    await _limit(request, response)
    data = await holidays(request, response, session, year=year, region=region)
    all_day = [
        ics.AllDay(
            f"hol-{region}-{i['date']}",
            date.fromisoformat(i["date"]),
            i["title_fa"] + (" (احتمالی)" if i["tentative"] else ""),
            i["title_en"],
        )
        for i in data["items"]
    ]
    for c in data["sudden"]:
        all_day += [
            ics.AllDay(
                f"cls-{c['id']}-{d}", date.fromisoformat(d), "تعطیلی ناگهانی", c["source_url"]
            )
            for d in c["dates"]
        ]
    body = ics.calendar(name=f"تعطیلات {region} {year}", all_day=all_day, now=clock.now())
    return Response(body, media_type="text/calendar; charset=utf-8")


FEED_LIMIT = 2000  # bookings in one calendar feed


@open_router.get(
    "/feeds/{secret}.ics",
    tags=["calendars"],
    response_class=PlainTextResponse,
    summary="A host's private ICS feed (bookings only)",
)
async def feed(secret: str, request: Request, response: Response, session: PublicDB) -> Response:
    await check(request, response, "feed", secret[:12])
    row = await find_across_tenants(
        session,
        select(CalendarFeed).where(
            CalendarFeed.secret_hash == hash_token(secret), CalendarFeed.revoked_at.is_(None)
        ),
    )
    if row is None:
        raise not_found()
    await bind_tenant(session, row.tenant_id)
    row = await session.get(CalendarFeed, row.id)
    assert row is not None  # noqa: S101
    rows = (
        await session.execute(
            select(Booking, EventType, Guest)
            .outerjoin(EventType, EventType.id == Booking.event_type_id)
            .outerjoin(Guest, Guest.booking_id == Booking.id)
            .where(
                Booking.host_ids.contains([row.host_id]),
                Booking.status.in_(("confirmed", "completed", "no_show")),
                Booking.start_at > clock.now() - timedelta(days=60),
            )
            .order_by(Booking.start_at)
            .limit(FEED_LIMIT)
        )
    ).all()
    entries: list[ics.Entry] = []
    # title, time, place and the guest's NAME only: no phone, no e-mail, no answers
    for b, et, guest in rows:
        who = guest.name if guest and guest.name else "مهمان حذف‌شده"
        # Feed subscribers do not inherit access to private conferences.
        detail = {} if b.location_kind in PRIVATE_LOCATIONS else b.location_detail or {}
        where = detail.get("address") or detail.get("url") or ""
        entries.append(
            ics.Entry(
                uid=b.id,
                start=b.start_at,
                end=b.end_at,
                summary=f"{et.title if et else ''} — {who}",
                location=str(where),
                sequence=b.reschedule_count,
            )
        )
    row.last_read_at = clock.now()
    body = ics.calendar(entries, name="وقت — رزروهای من", now=clock.now())
    etag = '"' + hash_token(body)[:16] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304)
    return Response(body, media_type="text/calendar; charset=utf-8", headers={"ETag": etag})


@open_router.get(
    "/webhook-event-types",
    tags=["webhooks"],
    summary="The events Vaght can deliver through Core integrations",
)
async def webhook_event_types() -> Any:
    from vaght_api.events.catalog import EVENTS

    return {
        "items": [{"type": t, "description": (m.__doc__ or "").strip()} for t, m in EVENTS.items()]
    }


_ = (default_calendar, json, ACTIVE, validate_username, LinkPreference, when_text, zone)
