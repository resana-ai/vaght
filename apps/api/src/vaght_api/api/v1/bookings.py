"""Bookings and links as the host and the coordinators see them."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import any_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.access import Access, access
from vaght_api.deps import PlatformDep, TenantDB
from vaght_api.domain.meetings import PRIVATE_LOCATIONS, visible_detail
from vaght_api.domain.statuses import ACTIVE
from vaght_api.domain.tz import Interval
from vaght_api.errors import Problem, problem_responses
from vaght_api.idempotency import IdempotentRoute
from vaght_api.listing import Counted, contains, listing
from vaght_api.models.booking import (
    Booking,
    BookingEvent,
    EventType,
    Guest,
    Hold,
    LinkPreference,
    SchedulingLink,
)
from vaght_api.models.hosting import Host
from vaght_api.pagination import Cursor, Limit, Page, paginate
from vaght_api.problems import invalid_transition, not_found
from vaght_api.schemas import host as s
from vaght_api.security import CurrentPrincipal
from vaght_api.services import availability as avail
from vaght_api.services import bookings, links, messages
from vaght_api.services.common import get, unseal
from vaght_api.services.events import audit
from vaght_api.services.reminders import queue_message
from vaght_api.settings import get_settings
from vaght_common.phone import is_iranian_mobile, normalize_phone

router = APIRouter(route_class=IdempotentRoute)
STD = problem_responses(401, 403, 404, 409, 422)


def _deps(request: Request) -> bookings.Deps:
    state = request.app.state
    return bookings.Deps(get_settings(), state.platform, state.gateway, state.reservations)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


@router.get("/partners/pazira/bookings/{booking_id}", tags=["bookings"], responses=STD)
async def pazira_meeting(
    booking_id: str,
    external_ref: Annotated[str, Query(pattern=r"^pazira:agd_[A-Za-z0-9]+$", max_length=120)],
    who: CurrentPrincipal,
    session: TenantDB,
) -> dict[str, str | None]:
    """Read only the scheduled time of a linked agenda item, without guest details."""
    if (
        who.kind != "service"
        or who.client_id != "pazira-api"
        or who.product != "pazira"
        or "vaght.agenda:read" not in who.scopes
        or not who.org_id
    ):
        raise Problem(403, "forbidden", "Pazira service token and organisation required")
    booking = await session.scalar(
        select(Booking).where(
            Booking.id == booking_id,
            Booking.tenant_id == who.org_id,
            Booking.external_ref == external_ref,
        )
    )
    if booking is None:
        raise not_found()
    return {
        "booking_id": booking.id,
        "status": booking.status,
        "starts_at": _iso(booking.start_at),
        "ends_at": _iso(booking.end_at),
    }


async def can_see(
    session: TenantDB, who: Access, booking: Booking, et: EventType | None = None
) -> tuple[bool, bool]:
    """(may see the booking, may see the guest's contact). A host sees their own with contact; an
    admin or coordinator sees the team's with contact; a member sees only theirs; a viewer sees
    team bookings without any contact (spec §3 "نقش‌ها")."""
    if who.host is not None and who.host.id in booking.host_ids:
        return True, True
    et = et or await session.get(EventType, booking.event_type_id)
    if et is not None and et.owner_kind == "team":
        if who.can_coordinate(et.coordinator_ids):
            return True, True
        if who.is_viewer or who.is_member:
            return who.is_viewer, False
    if who.is_admin:
        return True, True
    return who.is_viewer, False


def booking_out(
    b: Booking,
    et: EventType | None,
    guest: Guest | None,
    hosts: dict[str, Host],
    contact: bool,
    detail: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": b.id,
        "status": b.status,
        "event_type": {"id": b.event_type_id, "title": et.title if et else ""},
        "hosts": [
            {"id": h, "display_name": hosts[h].display_name if h in hosts else ""}
            for h in b.host_ids
        ],
        "start": b.start_at,
        "end": b.end_at,
        "duration_min": b.duration_min,
        "source": b.source,
        "external_ref": b.external_ref,
        "location_kind": b.location_kind,
        "guest_time_zone": b.guest_time_zone,
        "previous_booking_id": b.previous_booking_id,
        "reschedule_count": b.reschedule_count,
        "attendance_confirmed_at": b.attendance_confirmed_at,
        "no_show_party": b.no_show_party,
        "calendar_write": b.calendar_write,
        "conflict": b.conflict_noticed,
        "created_at": b.created_at,
        "agent_run_id": b.agent_run_id,
        "approval_id": b.approval_id,
        "guest": {
            "name": (guest.name if guest and guest.name else None),
            "deleted": bool(guest is None or guest.anonymised_at),
            "locale": guest.locale if guest else "fa",
        },
        "version": b.version,
    }
    if contact and guest is not None and not guest.anonymised_at:
        import json

        out["guest"].update(
            {
                "phone": unseal(b.tenant_id, guest.phone_enc),
                "email": unseal(b.tenant_id, guest.email_enc),
                "answers": json.loads(unseal(b.tenant_id, guest.answers_enc) or "{}"),
                "channels": guest.channels,
            }
        )
    if contact or (detail and b.location_kind not in PRIVATE_LOCATIONS):
        out["location"] = visible_detail(b.location_kind, b.status, b.location_detail)
    return out


@router.get(
    "/bookings",
    tags=["bookings"],
    responses=STD,
    summary="Bookings the caller may see (guest contact only where allowed)",
)
async def list_bookings(
    who: Annotated[Access, Depends(access("vaght.bookings:read"))],
    session: TenantDB,
    limit: Limit = 20,
    cursor: Cursor = None,
    status: str | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    event_type_id: str | None = None,
    external_ref: str | None = None,
    scope: Annotated[str, Query(pattern="^(mine|team)$")] = "mine",
    q: Annotated[
        str | None,
        Query(
            max_length=100,
            description="Words of the meeting's title, the guest's name, the reference or, for the team, a host's name",
        ),
    ] = None,
    location: Annotated[str | None, Query(max_length=16)] = None,
    conflict: bool | None = None,
    max_minutes: Annotated[int | None, Query(ge=1, le=1440)] = None,
    sort: Literal["-created", "start", "-start", "duration", "-duration"] = "-created",
) -> Counted[dict[str, Any]]:
    stmt = select(Booking).where(Booking.tenant_id == who.tenant_id)
    mine = who.host.id if who.host else ""
    if scope == "mine" or not (who.is_admin or who.is_viewer):
        # the same rule as can_see(), so that the pages are full and the count tells nothing more
        team_types = select(EventType.id).where(
            EventType.tenant_id == who.tenant_id, EventType.owner_kind == "team"
        )
        if scope == "mine" or not who.is_recruiter:
            team_types = team_types.where(EventType.coordinator_ids.contains([who.user_id]))
        stmt = stmt.where(
            or_(Booking.host_ids.contains([mine]), Booking.event_type_id.in_(team_types))
        )
    if status:
        stmt = stmt.where(Booking.status.in_(status.split(",")))
    if from_:
        stmt = stmt.where(Booking.start_at >= from_)
    if to:
        stmt = stmt.where(Booking.start_at < to)
    if event_type_id:
        stmt = stmt.where(Booking.event_type_id == event_type_id)
    if external_ref:
        stmt = stmt.where(Booking.external_ref == external_ref)
    if location:
        stmt = stmt.where(Booking.location_kind == location)
    if conflict is not None:
        stmt = stmt.where(Booking.conflict_noticed == conflict)
    if max_minutes:
        stmt = stmt.where(Booking.duration_min <= max_minutes)
    if q:
        title = select(EventType.title).where(EventType.id == Booking.event_type_id)
        guest = select(Guest.name).where(Guest.booking_id == Booking.id)
        team = select(func.string_agg(Host.display_name, "|")).where(
            Host.tenant_id == who.tenant_id, Host.id == any_(Booking.host_ids)
        )
        columns: list[Any] = [
            title.scalar_subquery(),
            guest.scalar_subquery(),
            Booking.external_ref,
        ]
        stmt = stmt.where(
            *contains(q, *columns, *([team.scalar_subquery()] if scope == "team" else []))
        )
    sorts = {
        "created": Booking.created_at,
        "start": Booking.start_at,
        "duration": Booking.duration_min,
    }
    page = await listing(
        session, stmt, sorts=sorts, sort=sort, id_=Booking.id, limit=limit, cursor=cursor
    )
    rows = page.rows
    hosts = {
        h.id: h
        for h in (await session.scalars(select(Host).where(Host.tenant_id == who.tenant_id))).all()
    }
    types, guests = await _types_and_guests(session, rows)
    items = []
    for b in rows:
        et = types.get(b.event_type_id)
        see, contact = await can_see(session, who, b, et)
        if not see:
            continue
        items.append(booking_out(b, et, guests.get(b.id), hosts, contact))
    return Counted(items=items, next_cursor=page.next_cursor, total=page.total)


async def _types_and_guests(
    session: AsyncSession, rows: Sequence[Booking]
) -> tuple[dict[str, EventType], dict[str, Guest]]:
    """What a page of bookings needs, in two queries whatever its length."""
    types = await session.scalars(
        select(EventType).where(EventType.id.in_({b.event_type_id for b in rows}))
    )
    guests = await session.scalars(select(Guest).where(Guest.booking_id.in_([b.id for b in rows])))
    return {t.id: t for t in types}, {g.booking_id: g for g in guests}


async def _visible(
    session: TenantDB, who: Access, booking_id: str, *, lock: bool = False
) -> tuple[Booking, EventType, bool]:
    booking = await get(session, Booking, booking_id, lock=lock)
    et = await get(session, EventType, booking.event_type_id)
    see, contact = await can_see(session, who, booking, et)
    if not see:
        raise not_found()
    return booking, et, contact


def _manage_rights(who: Access, booking: Booking, et: EventType) -> None:
    """Host of the booking, or a coordinator/admin of a team type may change it."""
    own = who.host is not None and who.host.id in booking.host_ids
    if not own and not (et.owner_kind == "team" and who.can_coordinate(et.coordinator_ids)):
        raise Problem(403, "forbidden", "Only the host or a coordinator can do this")


@router.get(
    "/bookings/{booking_id}",
    tags=["bookings"],
    responses=STD,
    summary="One booking and its history",
    description="Only confirmed participants receive location.url for Jitsi, Google Meet, Zoom and Teams. Managed Zoom and Google Meet require calendar_write to be ok. A pending write may require a refresh.",
)
async def get_booking(
    booking_id: str,
    who: Annotated[Access, Depends(access("vaght.bookings:read"))],
    session: TenantDB,
) -> Any:
    booking, et, contact = await _visible(session, who, booking_id)
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    hosts = {
        h.id: h
        for h in (await session.scalars(select(Host).where(Host.id.in_(booking.host_ids)))).all()
    }
    out = booking_out(booking, et, guest, hosts, contact, detail=True)
    out["can_reassign"] = (
        et.owner_kind == "team"
        and who.can_coordinate(et.coordinator_ids)
        and "vaght.bookings:write" in who.principal.scopes
    )
    history = (
        await session.scalars(
            select(BookingEvent)
            .where(BookingEvent.booking_id == booking.id)
            .order_by(BookingEvent.at)
        )
    ).all()
    if contact:
        asked = (booking.policy_snapshot or {}).get("questions")
        out["questions"] = [
            {k: q.get(k) for k in ("id", "label_fa", "label_en")}
            for q in (asked if asked is not None else et.questions)
        ]
        # a booking from before the question texts were kept with it shows the form of today
        out["questions_as_asked"] = asked is not None
    out["history"] = [
        {
            "type": h.type,
            "actor": h.actor,
            "at": h.at,
            "agent_run_id": h.agent_run_id,
            "approval_id": h.approval_id,
            "data": h.data,
        }
        for h in history
    ]
    return out


@router.post(
    "/bookings",
    status_code=201,
    tags=["bookings"],
    responses=STD,
    summary="Enter a booking by hand (a phone arrangement)",
)
async def manual_booking(
    body: s.ManualBookingIn,
    request: Request,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    host = who.require_host()
    et = await get(session, EventType, body.event_type_id)
    if et.owner_kind == "host" and et.host_id != host.id:
        raise not_found()
    if et.owner_kind == "team":
        who.require_coordinator(et.coordinator_ids)
    created = await bookings.create(
        session,
        _deps(request),
        event_type=et,
        start=body.start,
        guest=bookings.GuestInput(
            body.guest_name, body.guest_phone, body.guest_email, body.guest_time_zone
        ),
        duration_min=body.duration_min,
        location_choice=body.location_choice,
        source="manual",
        actor="host",
        actor_id=who.user_id,
        host_actor=True,
    )
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        who.principal,
        tenant_id=who.tenant_id,
        action="booking.created",
        target=created.booking.id,
        details={"source": "manual"},
    )
    hosts = {h.id: h for h in created.hosts}
    return booking_out(created.booking, et, created.guest, hosts, True, True)


@router.post("/bookings/{booking_id}/reschedule", tags=["bookings"], responses=STD)
async def host_reschedule(
    booking_id: str,
    body: s.HostRescheduleIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, _ = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    by = "host"
    created = await bookings.reschedule(
        session, _deps(request), booking, new_start=body.start, by=by, actor_id=who.user_id
    )
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        who.principal,
        tenant_id=who.tenant_id,
        action="booking.rescheduled",
        target=created.booking.id,
    )
    return booking_out(
        created.booking, et, created.guest, {h.id: h for h in created.hosts}, True, True
    )


@router.post("/bookings/{booking_id}/cancel", tags=["bookings"], responses=STD)
async def host_cancel(
    booking_id: str,
    body: s.HostCancelIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, contact = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    await bookings.cancel(
        session,
        _deps(request),
        booking,
        by="host",
        reason_code=body.reason_code,
        actor_id=who.user_id,
    )
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        who.principal,
        tenant_id=who.tenant_id,
        action="booking.cancelled",
        target=booking.id,
    )
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    return booking_out(booking, et, guest, {}, contact, True)


@router.post(
    "/bookings/{booking_id}/no-show",
    tags=["bookings"],
    responses=STD,
    summary="Mark a no-show (from 5 minutes after the start until 48 hours after the end)",
)
async def no_show(
    booking_id: str,
    body: s.NoShowIn,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, contact = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    await bookings.mark_no_show(session, booking, party=body.party, by="host", actor_id=who.user_id)
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    return booking_out(booking, et, guest, {}, contact)


@router.delete(
    "/bookings/{booking_id}/no-show",
    tags=["bookings"],
    responses=STD,
    summary="Undo a no-show within 48 hours",
)
async def undo_no_show(
    booking_id: str,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, contact = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    await bookings.revert_no_show(session, booking, by="host", actor_id=who.user_id)
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    return booking_out(booking, et, guest, {}, contact)


@router.post(
    "/bookings/{booking_id}/attended",
    tags=["bookings"],
    responses=STD,
    summary="«Did the guest come?» - yes",
)
async def attended(
    booking_id: str,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, contact = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    if booking.status != "confirmed":
        raise invalid_transition(booking.status, "completed")
    if not await bookings.complete(session, booking, host_id=who.user_id):
        raise Problem(409, "conflict", "The meeting has not started yet")
    booking.ask_attendance_at = None
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    return booking_out(booking, et, guest, {}, contact)


@router.post(
    "/bookings/{booking_id}/request-reschedule",
    status_code=202,
    tags=["bookings"],
    responses=STD,
    summary="Ask the guest to pick a new time",
)
async def request_reschedule(
    booking_id: str,
    body: s.RequestRescheduleIn,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, _ = await _visible(session, who, booking_id)
    _manage_rights(who, booking, et)
    if booking.status not in ACTIVE:
        raise invalid_transition(booking.status, "reschedule_requested")
    await queue_message(session, booking, "reschedule_request", "guest", channel="sms")
    return {"status": "requested"}


@router.post(
    "/bookings/{booking_id}/reassign",
    tags=["bookings"],
    responses=STD,
    summary="Give a member's place to another member of the pool",
)
async def reassign(
    booking_id: str,
    body: s.ReassignIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, contact = await _visible(session, who, booking_id, lock=True)
    if et.owner_kind != "team":
        raise Problem(409, "conflict", "Only team bookings can be reassigned")
    who.require_coordinator(et.coordinator_ids)
    if body.expected_version is not None and body.expected_version != booking.version:
        raise Problem(409, "conflict", "Booking changed. Review coverage again.")
    if body.coverage_pool_id:
        from vaght_api.models.booking import PoolMember

        if "vaght.teams:write" not in who.principal.scopes:
            raise Problem(403, "insufficient-scope", "Team access required")
        # Lock both seats in the same order even for opposite moves in different bookings.
        seats = await session.scalars(
            select(PoolMember)
            .where(
                PoolMember.pool_id == body.coverage_pool_id,
                PoolMember.host_id.in_([body.from_host_id, body.to_host_id]),
            )
            .order_by(PoolMember.host_id)
            .with_for_update()
        )
        members = {seat.host_id: seat for seat in seats}
        member = members.get(body.from_host_id)
        if (
            not member
            or not member.paused_until
            or booking.start_at >= member.paused_until
            or not body.to_host_id
            or not body.expected_version
            or body.coverage_pool_id
            not in [et.pool_id, *[p["pool_id"] for p in et.pool_any_of or []]]
            or body.to_host_id not in members
        ):
            raise Problem(409, "conflict", "The pause or team changed. Review coverage again.")
    result = await bookings.reassign(
        session,
        _deps(request),
        booking,
        from_host=body.from_host_id,
        to_host=body.to_host_id,
        by="host",
        actor_id=who.user_id,
    )
    if result is None:
        raise Problem(
            409, "slot-unavailable", "No eligible replacement. Review this booking again."
        )
    await queue_message(session, booking, "reassigned", "guest", channel="sms")
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    request.app.state.slot_cache.invalidate()
    return booking_out(
        booking,
        et,
        guest,
        {
            h.id: h
            for h in (
                await session.scalars(select(Host).where(Host.id.in_(booking.host_ids)))
            ).all()
        },
        contact,
    )


@router.post(
    "/bookings/{booking_id}/approve", tags=["bookings"], responses=STD, include_in_schema=False
)
async def approve(
    booking_id: str,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, _ = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    if booking.status != "pending_approval":
        raise invalid_transition(booking.status, "confirmed")
    await bookings.approve(session, booking, get_settings(), actor_id=who.user_id)
    return {"id": booking.id, "status": booking.status}


@router.post(
    "/bookings/{booking_id}/reject", tags=["bookings"], responses=STD, include_in_schema=False
)
async def reject(
    booking_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    booking, et, _ = await _visible(session, who, booking_id, lock=True)
    _manage_rights(who, booking, et)
    if booking.status != "pending_approval":
        raise invalid_transition(booking.status, "cancelled")
    await bookings.cancel(
        session,
        _deps(request),
        booking,
        by="host",
        reason_code="declined",
        actor_id=who.user_id,
        ignore_cutoff=True,
    )
    request.app.state.slot_cache.invalidate()
    return {"id": booking.id, "status": booking.status}


# --- holds and one-time links ---------------------------------------------------------------------------


def hold_out(h: Hold) -> dict[str, Any]:
    return {
        "id": h.id,
        "event_type_id": h.event_type_id,
        "scheduling_link_id": h.scheduling_link_id,
        "host_ids": h.host_ids,
        "start": h.start_at,
        "end": h.end_at,
        "expires_at": h.expires_at,
        "max_expires_at": h.max_expires_at,
        "status": h.status,
    }


async def _link_event_type(session: TenantDB, who: Access, event_type_id: str) -> EventType:
    et = await get(session, EventType, event_type_id)
    if et.owner_kind == "host":
        if who.host is None or who.host.id != et.host_id:
            raise not_found()
    else:
        who.require_coordinator(et.coordinator_ids)
    return et


@router.post("/holds", status_code=201, tags=["links"], responses=STD)
async def create_hold(
    body: s.HoldIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
) -> Any:
    et = await _link_event_type(session, who, body.event_type_id)
    hold = await links.create_hold(
        session,
        event_type=et,
        start=body.start,
        host_ids=body.hosts or None,
        ttl_hours=body.ttl_hours,
        created_by=who.user_id,
    )
    request.app.state.slot_cache.invalidate()
    return hold_out(hold)


@router.patch(
    "/holds/{hold_id}",
    tags=["links"],
    responses=STD,
    summary="Extend a hold (never beyond 72 hours from its creation)",
)
async def extend_hold(
    hold_id: str,
    body: s.HoldPatch,
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
) -> Any:
    hold = await get(session, Hold, hold_id, lock=True)
    await _link_event_type(session, who, hold.event_type_id)
    return hold_out(await links.extend_hold(session, hold, hours=body.extend_hours))


@router.delete("/holds/{hold_id}", status_code=204, tags=["links"], responses=STD)
async def release_hold(
    hold_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
) -> Response:
    hold = await get(session, Hold, hold_id, lock=True)
    await _link_event_type(session, who, hold.event_type_id)
    if hold.status == "active":
        await links.release_hold(session, hold)
    request.app.state.slot_cache.invalidate()
    return Response(status_code=204)


def link_out(
    link: SchedulingLink,
    holds: list[Hold],
    *,
    url: bool = True,
    prefs: list[LinkPreference] | None = None,
) -> dict[str, Any]:
    token = links.token_of(link) if url else None
    out: dict[str, Any] = {
        "id": link.id,
        "event_type_id": link.event_type_id,
        "status": link.status,
        "expires_at": link.expires_at,
        "max_uses": link.max_uses,
        "uses": link.uses,
        "external_ref": link.external_ref,
        "sent_count": link.sent_count,
        "last_sent_at": link.last_sent_at,
        "created_at": link.created_at,
        "source": link.source,
        "url": links.link_url(token) if token else None,
        "holds": [hold_out(h) for h in holds],
    }
    if prefs is not None:
        out["preferences"] = [
            {"id": p.id, "windows": p.windows, "submitted_at": p.submitted_at} for p in prefs
        ]
    return out


@router.post(
    "/scheduling-links",
    status_code=201,
    tags=["links"],
    responses=STD,
    summary="A one-time link for a candidate (Idempotency-Key supported)",
)
async def create_link(
    body: s.LinkIn,
    request: Request,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    et = await _link_event_type(session, who, body.event_type_id)
    if et.owner_kind == "team":
        from vaght_api.services import plans

        await plans.ensure_team_feature(platform, who.tenant_id, "links")
    made = await links.create_link(
        session,
        event_type=et,
        created_by=(who.principal.agent and f"agent:{who.principal.agent}") or who.user_id,
        prefill=body.prefill,
        required_host_ids=body.required_hosts,
        pool_any_of=body.pool_any_of,
        hold_count=body.holds.count,
        hold_ttl_hours=body.holds.ttl_hours,
        hold_from=body.holds.from_,
        hold_to=body.holds.to,
        max_uses=body.max_uses,
        expires_in_days=body.expires_in_days,
        external_ref=body.external_ref,
        source="mcp" if who.principal.is_agent else "api",
        agent_run_id=who.principal.agent,
    )
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        who.principal,
        tenant_id=who.tenant_id,
        action="link.created",
        target=made.link.id,
        details={"external_ref": body.external_ref},
    )
    response.headers["Location"] = f"/v1/scheduling-links/{made.link.id}"
    return {**link_out(made.link, made.holds), "url": made.url}


@router.get("/scheduling-links", tags=["links"], responses=STD)
async def list_links(
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
    limit: Limit = 20,
    cursor: Cursor = None,
    status: str | None = None,
    external_ref: str | None = None,
) -> Page[dict[str, Any]]:
    who.require_member()
    stmt = select(SchedulingLink).where(SchedulingLink.tenant_id == who.tenant_id)
    if not who.can_coordinate():
        stmt = stmt.where(SchedulingLink.created_by == who.user_id)
    if status:
        stmt = stmt.where(SchedulingLink.status == status)
    if external_ref:
        stmt = stmt.where(SchedulingLink.external_ref == external_ref)
    rows, nxt = await paginate(
        session,
        stmt,
        created_at=SchedulingLink.created_at,
        id_=SchedulingLink.id,
        limit=limit,
        cursor=cursor,
    )
    holds: dict[str, list[Hold]] = {link.id: [] for link in rows}
    for hold in await session.scalars(
        select(Hold).where(Hold.scheduling_link_id.in_(list(holds))).order_by(Hold.start_at)
    ):
        holds[str(hold.scheduling_link_id)].append(hold)
    out = [link_out(link, holds[link.id]) for link in rows]
    return Page(items=out, next_cursor=nxt)


async def _link_for(
    session: TenantDB, who: Access, link_id: str, *, lock: bool = False
) -> SchedulingLink:
    link = await get(session, SchedulingLink, link_id, lock=lock)
    if link.created_by != who.user_id:
        et = await session.get(EventType, link.event_type_id)
        if et is None or not (et.owner_kind == "team" and who.can_coordinate(et.coordinator_ids)):
            raise not_found()
    return link


@router.get(
    "/scheduling-links/{link_id}",
    tags=["links"],
    responses=STD,
    summary="A link, its holds and the candidate's preferred windows",
)
async def get_link(
    link_id: str, who: Annotated[Access, Depends(access("vaght.links:write"))], session: TenantDB
) -> Any:
    link = await _link_for(session, who, link_id)
    holds = (
        await session.scalars(
            select(Hold).where(Hold.scheduling_link_id == link.id).order_by(Hold.start_at)
        )
    ).all()
    prefs = (
        await session.scalars(
            select(LinkPreference)
            .where(LinkPreference.scheduling_link_id == link.id)
            .order_by(LinkPreference.submitted_at)
        )
    ).all()
    out = link_out(link, list(holds), prefs=list(prefs))
    suggestions: list[datetime] = []
    if prefs and link.status == "active":
        et = await session.get(EventType, link.event_type_id)
        if et is not None:
            plan = await avail.plan_for(session, et, link=link)
            for window in prefs[-1].windows:
                lo = datetime.fromisoformat(window["start"].replace("Z", "+00:00"))
                hi = datetime.fromisoformat(window["end"].replace("Z", "+00:00"))
                slots, _ = await avail.compute(
                    session,
                    plan,
                    Interval(lo, min(hi, lo.replace(tzinfo=lo.tzinfo) + (hi - lo))),
                    own_link_id=link.id,
                )
                suggestions += [sl.start for sl in slots[:3]]
    out["suggestions"] = suggestions[:9]
    return out


@router.post(
    "/scheduling-links/{link_id}/send",
    tags=["links"],
    responses=STD,
    summary="Send the link to the candidate (at most 3 times)",
)
async def send_link(
    link_id: str,
    body: s.SendLinkIn,
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    link = await _link_for(session, who, link_id, lock=True)
    if link.status != "active":
        raise Problem(410, "link-unavailable", "This link is no longer active")
    if link.sent_count >= links.MAX_SENDS:
        raise Problem(409, "conflict", "The link was already sent three times")
    prefill = links.prefill_of(link)
    if body.to is None:
        raw_phone = str(prefill.get("phone") or "").strip()
        email = str(prefill.get("email") or "").strip()
    else:
        # An explicit destination replaces the saved contacts for this send only.
        target = body.to.strip()
        raw_phone, email = ("", target) if "@" in target else (target, "")
    if not raw_phone and not email:
        raise Problem(422, "validation-error", "No phone or e-mail to send to")
    phone = normalize_phone(raw_phone) if raw_phone else None
    caps = await platform.capabilities()
    channel = body.channel or (
        "sms" if phone and is_iranian_mobile(phone) and caps.sms else "email"
    )
    if channel == "sms":
        if not phone:
            raise Problem(422, "validation-error", "A phone number is needed to send a text")
        destination = phone
    else:
        if "@" not in email:
            raise Problem(422, "validation-error", "An e-mail address is needed to send an e-mail")
        destination = email
    et = await session.get(EventType, link.event_type_id)
    text = messages.render(
        "link_invite",
        body.locale,
        channel,
        {
            "title": et.title if et else "",
            "org": who.host.display_name if who.host else "",
            "manage_url": links.link_url(links.token_of(link) or ""),
            "expires": link.expires_at,
            "cal": "jalali" if body.locale == "fa" else "gregorian",
            "tz": "Asia/Tehran",
        },
    )
    message_id = await platform.send_message(
        channel=channel,
        to=destination,
        body=text.body,
        subject=text.subject if channel == "email" else None,
        locale=body.locale,
        org_id=who.tenant_id,
        idempotency_key=f"link:{link.id}:{link.sent_count + 1}",
    )
    link.sent_count += 1
    link.last_sent_at = clock.now()
    return {
        "id": link.id,
        "channel": channel,
        "message_id": message_id,
        "sent_count": link.sent_count,
    }


@router.post("/scheduling-links/{link_id}/revoke", tags=["links"], responses=STD)
async def revoke_link(
    link_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.links:write"))],
    session: TenantDB,
) -> Any:
    link = await _link_for(session, who, link_id, lock=True)
    await links.revoke(session, link)
    request.app.state.slot_cache.invalidate()
    return {"id": link.id, "status": link.status}


_ = (Header, normalize_phone)
