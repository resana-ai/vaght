"""Bookings: create, reschedule, cancel, attendance, no-show, reassignment.

The double-booking guarantee is the database's: every active booking and hold writes one
``host_blocks`` row per attending host, and ``EXCLUDE USING gist (host_id WITH =, blocked WITH &&)
WHERE (active)`` refuses overlaps (spec §4, §5). The code around it only makes the common case fast
and the failure case polite: the engine proposes who attends, the insert is attempted inside a
savepoint, and a conflict means "next member" (round robin, three tries) or ``409 slot-unavailable``
with alternatives.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain import quiet_hours
from vaght_api.domain import slots as engine
from vaght_api.domain.display import default_calendar, when_text
from vaght_api.domain.meetings import HOST_LINKS, LOCATION_KINDS, checked_link, new_jitsi_room
from vaght_api.domain.statuses import ACTIVE, can_move
from vaght_api.domain.tokens import hash_token, keyed_hash, new_token
from vaght_api.domain.tz import MIN, Interval
from vaght_api.errors import Problem
from vaght_api.ids import new_id
from vaght_api.models.booking import (  # noqa: F401
    Booking,
    BookingEvent,
    EventType,
    Guest,
    Hold,
    HostBlock,
    OtpChallenge,
    Reminder,
    RoundRobinState,
    SchedulingLink,
)
from vaght_api.models.hosting import CalendarLink, CalendarWrite, Host, HostSettings, OrgSettings
from vaght_api.problems import invalid_transition, not_found
from vaght_api.services import availability as avail
from vaght_api.services.calendars import (
    CalendarGateway,
    NotConnected,
    ProviderDown,
    queue_write,
    zoom_available,
)
from vaght_api.services.common import lock_hosts, phone_key, seal, unseal
from vaght_api.services.events import publish
from vaght_api.services.reservations import Reservation, ReservationStore
from vaght_api.settings import Settings
from vaght_common.persian import normalize_text
from vaght_common.phone import is_iranian_mobile, normalize_phone

log = structlog.get_logger()

EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,24}$")
RESCHEDULE_LIMIT = 3
ROUND_ROBIN_TRIES = 3
LATE_CANCEL = timedelta(hours=24)
NO_SHOW_FROM = timedelta(minutes=5)
NO_SHOW_UNTIL = timedelta(hours=48)
ASK_AFTER = timedelta(minutes=10)
COMPLETE_AFTER = timedelta(hours=2)


@dataclass(slots=True)
class GuestInput:
    name: str
    phone: str | None = None
    email: str | None = None
    time_zone: str = "Asia/Tehran"
    locale: str = "fa"
    calendar: str | None = None
    channels: list[str] = field(default_factory=list)
    resana_user_id: str | None = None


@dataclass(slots=True)
class Deps:
    """What a booking use case needs besides the database."""

    settings: Settings
    platform: Any
    gateway: CalendarGateway
    reservations: ReservationStore


@dataclass(slots=True)
class Created:
    booking: Booking
    guest: Guest
    manage_token: str
    event_type: EventType
    hosts: list[Host]
    reminders: list[datetime]


def clean_guest(raw: GuestInput, event_type: EventType) -> GuestInput:
    """Name plus one way to reach the guest (the host may require phone or e-mail)."""
    name = normalize_text(raw.name)[:120]
    if len(name) < 2:
        raise Problem(
            422,
            "validation-error",
            "Name required",
            errors=[{"loc": ["guest", "name"], "msg": "required", "type": "missing"}],
        )
    phone = normalize_phone(raw.phone) if raw.phone else None
    if raw.phone and phone is None:
        raise Problem(
            422,
            "validation-error",
            "Invalid phone number",
            errors=[{"loc": ["guest", "phone"], "msg": "invalid", "type": "value_error"}],
        )
    email = raw.email.strip().lower() if raw.email else None
    if email and not EMAIL.match(email):
        raise Problem(
            422,
            "validation-error",
            "Invalid e-mail address",
            errors=[{"loc": ["guest", "email"], "msg": "invalid", "type": "value_error"}],
        )
    need = event_type.contact_required
    if (need == "phone" and not phone) or (need == "email" and not email) or not (phone or email):
        raise Problem(
            422,
            "validation-error",
            "A way to reach you is required",
            errors=[
                {
                    "loc": ["guest", need if need != "any" else "phone"],
                    "msg": "required",
                    "type": "missing",
                }
            ],
        )
    return GuestInput(
        name=name,
        phone=phone,
        email=email,
        time_zone=raw.time_zone,
        locale="en" if raw.locale == "en" else "fa",
        calendar=raw.calendar,
        channels=[c for c in raw.channels if c in GUEST_CHANNELS],
        resana_user_id=raw.resana_user_id,
    )


def clean_answers(event_type: EventType, answers: dict[str, Any]) -> dict[str, Any]:
    """Only the questions the event type asks; a required one must be answered."""
    out: dict[str, Any] = {}
    for q in event_type.questions:
        qid = str(q["id"])
        value = answers.get(qid)
        if value in (None, "", []):
            if q.get("required"):
                raise Problem(
                    422,
                    "validation-error",
                    "A required question is unanswered",
                    errors=[{"loc": ["answers", qid], "msg": "required", "type": "missing"}],
                )
            continue
        kind = q.get("type", "text")
        if kind in {"text", "long_text", "phone", "link"}:
            out[qid] = normalize_text(str(value))[: 2000 if kind == "long_text" else 300]
        elif kind == "choice":
            if str(value) not in {str(o) for o in q.get("options", [])}:
                raise Problem(
                    422,
                    "validation-error",
                    "Not one of the options",
                    errors=[
                        {"loc": ["answers", qid], "msg": "invalid choice", "type": "value_error"}
                    ],
                )
            out[qid] = str(value)
        elif kind == "multi_choice":
            options = {str(o) for o in q.get("options", [])}
            picked = [str(v) for v in (value if isinstance(value, list) else [value])]
            if not set(picked) <= options:
                raise Problem(
                    422,
                    "validation-error",
                    "Not one of the options",
                    errors=[
                        {"loc": ["answers", qid], "msg": "invalid choice", "type": "value_error"}
                    ],
                )
            out[qid] = picked
    return out


def pick_location(
    event_type: EventType, choice: str | None, allowed: Sequence[str]
) -> tuple[str, dict[str, Any]]:
    """One of the event type's (up to three) places; the guest's choice is its ``kind`` or index."""
    options = [loc for loc in event_type.locations if loc.get("kind") in LOCATION_KINDS]
    if not options:
        return "custom", {}
    chosen = options[0]
    if choice:
        match = next(
            (
                loc
                for i, loc in enumerate(options)
                if choice in {str(loc["kind"]), str(i), str(loc.get("id", ""))}
            ),
            None,
        )
        if match is None:
            raise Problem(
                422,
                "validation-error",
                "That place is not offered",
                errors=[{"loc": ["location_choice"], "msg": "unknown", "type": "value_error"}],
            )
        chosen = match
    kind = str(chosen["kind"])
    if allowed and kind not in allowed:
        raise Problem(409, "location-not-allowed", "This place is not allowed by the organisation")
    return kind, {k: v for k, v in chosen.items() if k not in {"kind"}}


# --- availability checks -----------------------------------------------------------------------


async def alternatives(
    session: AsyncSession,
    plan: avail.Plan,
    around: datetime,
    *,
    count: int = 3,
    now: datetime | None = None,
    own_link_id: str | None = None,
    reservations: Sequence[Reservation] = (),
) -> list[datetime]:
    """The next ``count`` free starts after ``around`` (or the nearest ones, if none follow)."""
    now = now or clock.now()
    for span_days in (3, 14, 40):
        query = Interval(
            max(around, now) - timedelta(days=1 if span_days == 3 else 0),
            max(around, now) + timedelta(days=span_days),
        )
        slots, _ = await avail.compute(
            session, plan, query, now=now, own_link_id=own_link_id, reservations=reservations
        )
        later = [s.start for s in slots if s.start > around]
        if len(later) >= count or span_days == 40:
            return later[:count]
    return []


def classify(plan: avail.Plan, loaded: avail.Loaded, start: datetime, now: datetime) -> Problem:
    """Why a requested start cannot be booked, as the right problem type for the guest (the
    detailed reason codes stay with the host's ``availability/explain``)."""
    reasons = engine.explain(plan.team, loaded.inputs, plan.rules, start, now=now)
    codes = {r["code"] for r in reasons}
    if codes & {"min_notice", "outside_window", "outside_hours", "holiday"} and not codes & {
        "busy",
        "member_busy",
        "hold",
    }:
        return Problem(422, "outside-booking-window", "Outside the bookable range")
    if codes == {"daily_cap"} or (codes and codes <= {"daily_cap"}):
        return Problem(409, "cap-reached", "The limit for that day or week is reached")
    return Problem(409, "slot-unavailable", "This time is no longer available")


async def external_recheck(
    session: AsyncSession,
    deps: Deps,
    plan: avail.Plan,
    host_ids: Sequence[str],
    start: datetime,
    end: datetime,
    *,
    ignore_booking_id: str | None = None,
) -> list[str]:
    """Ask the attending hosts' calendars once more for exactly this period (1.5 s each) before
    confirming. Returns hosts whose calendar was unreachable; raises ``slot-unavailable`` when a
    reachable calendar says busy, and ``calendar-stale`` when the policy is ``block``."""
    et = plan.event_type
    settings = deps.settings
    unreachable: list[str] = []
    probe_start = start - et.buffer_before * MIN
    probe_end = end + et.buffer_after * MIN
    for host_id in host_ids:
        host = plan.hosts[host_id]
        links = (
            await session.scalars(
                select(CalendarLink).where(
                    CalendarLink.host_id == host_id,
                    CalendarLink.check_conflicts.is_(True),
                    CalendarLink.status == "active",
                    CalendarLink.provider != "internal",
                )
            )
        ).all()
        policy = et.stale_calendar_policy or ("accept" if et.kind == "one_on_one" else "block")
        for link in links:
            try:
                busy = await deps.gateway.free_busy(
                    link, host, probe_start, probe_end, timeout=settings.live_busy_timeout_seconds
                )
            except ProviderDown, NotConnected, TimeoutError:
                unreachable.append(host_id)
                if policy == "block":
                    raise Problem(
                        409, "calendar-stale", "A calendar could not be checked"
                    ) from None
                continue
            own = await session.scalars(
                select(Booking).where(
                    Booking.host_ids.contains([host_id]),
                    Booking.status.in_(tuple(ACTIVE)),
                    Booking.calendar_write == "ok",
                    Booking.id != (ignore_booking_id or ""),
                )
            )
            mine = [Interval(b.start_at, b.end_at) for b in own.all()]
            for span in busy:
                if any(
                    abs(span.start - m.start) < timedelta(seconds=61)
                    and abs(span.end - m.end) < timedelta(seconds=61)
                    for m in mine
                ):
                    continue
                if span.overlaps(Interval(probe_start, probe_end)):
                    raise Problem(409, "slot-unavailable", "This time is no longer available")
    return unreachable


# --- creating -----------------------------------------------------------------------------------


async def _open_booking_check(
    session: AsyncSession, deps: Deps, host_id: str, tenant_id: str, phone: str | None
) -> None:
    """At most N open bookings per phone number with one host (default 3), serialised by an
    advisory lock on (host, HMAC of the number) so two parallel requests cannot both pass."""
    if not phone:
        return
    key = phone_key(tenant_id, phone)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"open:{host_id}:{key}"},
    )
    limit = await session.scalar(
        select(HostSettings.max_open_bookings_per_phone).where(HostSettings.host_id == host_id)
    )
    open_count = await session.scalar(
        select(func.count())
        .select_from(Booking)
        .join(Guest, Guest.booking_id == Booking.id)
        .where(
            Guest.phone_key == key,
            Booking.host_ids.contains([host_id]),
            Booking.status.in_(tuple(ACTIVE)),
            Booking.start_at > clock.now(),
        )
    )
    if (open_count or 0) >= (limit or 3):
        raise Problem(429, "open-booking-limit", "Too many open bookings", retry_after=3600)


def _block_range(start: datetime, end: datetime, et: EventType) -> Range[datetime]:
    return Range(start - et.buffer_before * MIN, end + et.buffer_after * MIN, bounds="[)")


async def _insert_blocks(
    session: AsyncSession, booking: Booking, et: EventType, host_ids: Sequence[str]
) -> None:
    """One block per attending host; raises ``IntegrityError`` (``23P01``) when any overlaps.

    Expired holds that still sit in the way are deactivated first: ``now()`` cannot be part of
    the constraint's predicate, so the insert does that housekeeping itself."""
    await lock_hosts(session, host_ids)
    span = _block_range(booking.start_at, booking.end_at, et)
    await session.execute(
        text(
            "UPDATE host_blocks SET active = false WHERE source = 'hold' AND active "
            "AND expires_at IS NOT NULL AND expires_at <= :now AND host_id = ANY(:hosts) "
            "AND blocked && tstzrange(:lo, :hi, '[)')"
        ),
        {"now": clock.now(), "hosts": list(host_ids), "lo": span.lower, "hi": span.upper},
    )
    for host_id in host_ids:
        session.add(
            HostBlock(
                tenant_id=booking.tenant_id,
                host_id=host_id,
                blocked=span,
                source="booking",
                source_id=booking.id,
                active=True,
            )
        )
    await session.flush()


def _is_overlap(exc: IntegrityError) -> bool:
    return (
        "ex_host_blocks_no_overlap" in str(exc.orig) or getattr(exc.orig, "sqlstate", "") == "23P01"
    )


async def _release_link_holds(
    session: AsyncSession, link: SchedulingLink, keep: str | None = None
) -> None:
    holds = (
        await session.scalars(
            select(Hold).where(Hold.scheduling_link_id == link.id, Hold.status == "active")
        )
    ).all()
    for hold in holds:
        hold.status = "converted" if hold.id == keep else "released"
    ids = [h.id for h in holds]
    if ids:
        await session.execute(
            update(HostBlock)
            .where(HostBlock.source == "hold", HostBlock.source_id.in_(ids))
            .values(active=False)
        )


async def create(
    session: AsyncSession,
    deps: Deps,
    *,
    event_type: EventType,
    start: datetime,
    guest: GuestInput,
    answers: dict[str, Any] | None = None,
    duration_min: int | None = None,
    location_choice: str | None = None,
    source: str = "page",
    utm: dict[str, str] | None = None,
    link: SchedulingLink | None = None,
    reservation: Reservation | None = None,
    device: str | None = None,
    agent_run_id: str | None = None,
    approval_id: str | None = None,
    external_ref: str | None = None,
    previous: Booking | None = None,
    actor: str = "guest",
    actor_id: str | None = None,
    host_actor: bool = False,
    now: datetime | None = None,
) -> Created:
    """Confirm a booking at ``start`` (UTC). ``host_actor`` lets a host place a manual booking
    outside minimum notice (a phone arrangement); everything else obeys the engine."""
    now = now or clock.now()
    start = start.astimezone(UTC)
    et = event_type
    if et.status == "archived":
        raise Problem(404, "not-found", "Not found")
    if source == "mcp" and not et.allow_agent_bookings:
        raise Problem(403, "agent-bookings-disabled", "Booking through an assistant is turned off")
    if et.price and source == "mcp":
        raise Problem(
            409, "human-action-required", "A paid meeting needs a person", requires_human=True
        )
    org = await session.get(OrgSettings, et.tenant_id)
    allowed = org.allowed_locations if org else []
    location_kind, location_detail = pick_location(et, location_choice, allowed)
    if location_kind in {"meet", "jitsi", "zoom_managed"}:
        # Conference links belong to the booking and are only assigned after confirmation.
        location_detail = {"label": location_detail.get("label")}
        if location_kind == "zoom_managed":
            owner = await session.get(Host, et.host_id) if et.host_id else None
            if (
                et.owner_kind != "host"
                or owner is None
                or owner.tenant_id != et.tenant_id
                or not await zoom_available(deps.platform, deps.settings, owner)
            ):
                raise Problem(409, "zoom-unavailable", "Managed Zoom is unavailable for this host")
        if location_kind == "jitsi" and not deps.settings.jitsi_base_url:
            raise Problem(409, "jitsi-unavailable", "The Jitsi service is disabled")
    if location_kind in HOST_LINKS:
        location_detail = {
            "label": location_detail.get("label"),
            "url": checked_link(location_kind, location_detail.get("url")),
        }
    if location_kind == "sohbat":
        if not deps.settings.sohbat_available:
            raise Problem(409, "sohbat-unavailable", "Sohbat rooms are not enabled")
        # A host-provided link must never impersonate a reserved room.
        location_detail.pop("url", None)
    guest = clean_guest(guest, et)
    asked: list[dict[str, Any]] | None
    if previous is None:
        answers = clean_answers(et, answers or {})
        asked = [
            {k: q.get(k) for k in ("id", "label_fa", "label_en")}
            for q in et.questions
            if q["id"] in answers
        ]
    else:  # a move keeps what the guest was asked and said, also after the host changed the form
        answers = answers or {}
        asked = (previous.policy_snapshot or {}).get("questions")
    duration = duration_min or et.durations[0]
    if duration not in et.durations:
        raise Problem(422, "validation-error", "Duration not offered")
    plan = await avail.plan_for(session, et, duration_min=duration, link=link, now=now)
    end = start + duration * MIN
    reservations = await deps.reservations.active(plan.host_ids, exclude_device=device)
    own_link = link.id if link else None
    ignore = previous.id if previous else None
    rules = plan.rules
    if host_actor:
        rules = engine.Rules(
            rules.duration_min, rules.step_min, rules.buffer_before, rules.buffer_after, 0, 365
        )
    loaded = await avail.load_inputs(
        session,
        plan,
        Interval(start - timedelta(days=1), end + timedelta(days=1)),
        now=now,
        own_link_id=own_link,
        ignore_booking_id=ignore,
        reservations=reservations,
    )
    # the stale-calendar rule of the event type, before anything is promised
    if (
        loaded.stale
        and (et.stale_calendar_policy or ("accept" if et.kind == "one_on_one" else "block"))
        == "block"
    ):
        raise Problem(409, "calendar-stale", "A calendar is out of date")
    tried: list[str] = []
    chosen: tuple[str, ...] | None = None
    for _ in range(ROUND_ROBIN_TRIES):
        chosen = engine.assign(plan.team, loaded.inputs, rules, start, now=now, exclude=tried)
        if chosen is None:
            break
        try:
            await external_recheck(
                session, deps, plan, chosen, start, end, ignore_booking_id=ignore
            )
        except Problem as exc:
            if exc.slug == "slot-unavailable" and plan.team.pools:
                tried.extend(h for h in chosen if h not in plan.team.required)
                chosen = None
                continue
            raise
        break
    if chosen is None:
        problem = (
            classify(plan, loaded, start, now)
            if not tried
            else Problem(409, "slot-unavailable", "This time is no longer available")
        )
        if problem.slug == "slot-unavailable":
            alts = await alternatives(
                session, plan, start, now=now, own_link_id=own_link, reservations=reservations
            )
            problem.extra["alternatives"] = [
                {"start": a.isoformat().replace("+00:00", "Z")} for a in alts
            ]
        raise problem
    primary = chosen[0]
    await _open_booking_check(session, deps, primary, et.tenant_id, guest.phone)

    booking_id = new_id("bkg")
    chain_id = previous.chain_id or previous.id if previous else booking_id
    manage_token = new_token()
    booking: Booking | None = None
    attempts = 0
    while True:
        attempts += 1
        booking = Booking(
            id=booking_id,
            tenant_id=et.tenant_id,
            event_type_id=et.id,
            host_ids=list(chosen),
            start_at=start,
            end_at=end,
            duration_min=duration,
            status="pending_approval" if et.requires_approval and not host_actor else "confirmed",
            guest_time_zone=guest.time_zone,
            guest_calendar=guest.calendar or default_calendar(guest.time_zone, guest.locale),
            location_kind=location_kind,
            location_detail=location_detail,
            source=source,
            external_ref=external_ref or (link.external_ref if link else None),
            previous_booking_id=previous.id if previous else None,
            chain_id=chain_id,
            reschedule_count=(previous.reschedule_count + 1) if previous else 0,
            utm=utm or {},
            agent_run_id=agent_run_id,
            approval_id=approval_id,
            scheduling_link_id=link.id if link else None,
            policy_snapshot={
                "self_service_cutoff_min": et.self_service_cutoff_min,
                **({"questions": asked} if asked is not None else {}),
            },
            created_at=now,
            updated_at=now,
        )
        try:
            async with session.begin_nested():
                if link is not None:
                    await _release_link_holds(session, link)
                session.add(booking)
                await session.flush()
                await _insert_blocks(session, booking, et, chosen)
            break
        except IntegrityError as exc:
            if not _is_overlap(exc):
                raise
            if plan.team.pools and attempts < ROUND_ROBIN_TRIES:
                tried.extend(h for h in chosen if h not in plan.team.required)
                reload = await avail.load_inputs(
                    session,
                    plan,
                    Interval(start - timedelta(days=1), end + timedelta(days=1)),
                    now=now,
                    own_link_id=own_link,
                    ignore_booking_id=ignore,
                )
                again = engine.assign(
                    plan.team, reload.inputs, rules, start, now=now, exclude=tried
                )
                if again is not None:
                    chosen = again
                    continue
            alts = await alternatives(session, plan, start, now=now, own_link_id=own_link)
            raise Problem(
                409,
                "slot-unavailable",
                "This time is no longer available",
                alternatives=[{"start": a.isoformat().replace("+00:00", "Z")} for a in alts],
            ) from exc

    guest_row = Guest(
        id=new_id("gst"),
        tenant_id=et.tenant_id,
        booking_id=booking.id,
        name=guest.name,
        phone_enc=seal(et.tenant_id, guest.phone),
        phone_key=phone_key(et.tenant_id, guest.phone) if guest.phone else None,
        phone_is_iranian=bool(guest.phone and is_iranian_mobile(guest.phone)),
        email_enc=seal(et.tenant_id, guest.email),
        resana_user_id=guest.resana_user_id,
        answers_enc=seal(et.tenant_id, __import__("json").dumps(answers, ensure_ascii=False))
        if answers
        else None,
        channels=guest.channels,
        locale=guest.locale,
        manage_token_hash=hash_token(manage_token),
        manage_token_enc=seal(et.tenant_id, manage_token),
        created_at=now,
        updated_at=now,
    )
    if previous is not None:  # a reschedule keeps the guest's manage link
        old = await session.scalar(select(Guest).where(Guest.booking_id == previous.id))
        if old is not None:
            guest_row.manage_token_hash = old.manage_token_hash
            guest_row.manage_token_enc = old.manage_token_enc
            old.manage_token_hash = f"~{previous.id}"[:64]
            old.manage_token_enc = None
            manage_token = unseal(et.tenant_id, guest_row.manage_token_enc) or ""
    session.add(guest_row)
    if reservation is not None:
        await deps.reservations.release(reservation.id)
    await _count_assignment(session, plan, chosen, now)
    await _after_create(
        session, deps, booking, guest_row, et, plan, link, previous, actor, actor_id, now
    )
    hosts = [plan.hosts[h] for h in chosen]
    planned = await schedule_reminders(session, booking, guest_row, guest, et, hosts[0], now)
    return Created(booking, guest_row, manage_token, et, hosts, planned)


async def _count_assignment(
    session: AsyncSession, plan: avail.Plan, chosen: Sequence[str], now: datetime
) -> None:
    """Fairness memory: the member who got the booking is the one who was last assigned."""
    for pool_id in plan.pools:
        for host_id in chosen:
            row = await session.get(RoundRobinState, (pool_id, host_id))
            if row is None:
                pool_hosts = {
                    m.host_id for p in plan.team.pools if p.pool_id == pool_id for m in p.members
                }
                if host_id not in pool_hosts:
                    continue
                row = RoundRobinState(
                    pool_id=pool_id,
                    host_id=host_id,
                    tenant_id=plan.event_type.tenant_id,
                    bookings_in_window=0,
                    window_days=30,
                )
                session.add(row)
            row.bookings_in_window += 1
            row.last_assigned_at = now


async def _after_create(
    session: AsyncSession,
    deps: Deps,
    booking: Booking,
    guest: Guest,
    et: EventType,
    plan: avail.Plan,
    link: SchedulingLink | None,
    previous: Booking | None,
    actor: str,
    actor_id: str | None,
    now: datetime,
) -> None:
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="rescheduled" if previous else "created",
            actor=actor,
            actor_id=actor_id,
            agent_run_id=booking.agent_run_id,
            approval_id=booking.approval_id,
            at=now,
            data={"previous_booking_id": previous.id} if previous else {},
        )
    )
    if link is not None and previous is None:
        link.uses += 1
        if link.uses >= link.max_uses:
            link.status = "used"
            link.closed_at = now
    if previous is not None:
        await _retire(session, previous, "rescheduled", now)
        publish(
            session,
            "vaght.booking.rescheduled",
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            previous_booking_id=previous.id,
            rescheduled_by=actor if actor in {"host", "guest", "agent"} else "host",
            external_ref=booking.external_ref,
        )
    else:
        publish(
            session,
            "vaght.booking.created",
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            event_type_id=et.id,
            host_ids=booking.host_ids,
            location_kind=booking.location_kind,
            source=booking.source,
            external_ref=booking.external_ref,
            guest_resana_user_id=guest.resana_user_id,
        )
    await schedule_calendar_writes(session, booking, deps.settings)


async def schedule_calendar_writes(
    session: AsyncSession, booking: Booking, settings: Settings
) -> None:
    """Only one calendar issues a Meet URL. Other panelists receive that same room."""
    targets = (
        await session.execute(
            select(Host, CalendarLink)
            .join(CalendarLink, CalendarLink.host_id == Host.id)
            .where(
                Host.id.in_(booking.host_ids),
                Host.tenant_id == booking.tenant_id,
                CalendarLink.tenant_id == booking.tenant_id,
                CalendarLink.write_target.is_(True),
                CalendarLink.status == "active",
                CalendarLink.provider != "internal",
            )
            .order_by(Host.id)
        )
    ).all()
    organizer = None
    if booking.location_kind == "meet":
        organizer = next(
            (
                link.id
                for _, link in targets
                if link.provider == "google" and link.connection_id and link.scope_level == "events"
            ),
            None,
        )
        if not organizer or not settings.google_calendar or settings.platform_mode != "http":
            raise Problem(
                409,
                "meet-unavailable",
                "Google Meet requires a connected calendar with event access",
            )
    if booking.status != "confirmed":
        return
    if booking.location_kind == "jitsi" and not booking.location_detail.get("url"):
        booking.location_detail = {
            **booking.location_detail,
            "url": new_jitsi_room(settings.jitsi_base_url),
        }
    if booking.location_kind == "zoom_managed":
        # Anchor the meeting in the host's permanent internal calendar. An external
        # write target is optional and gets only a copy after the room is ready.
        if (
            not settings.zoom_managed_enabled
            or settings.platform_mode != "http"
            or len(booking.host_ids) != 1
        ):
            raise Problem(409, "zoom-unavailable", "Managed Zoom requires a personal host")
        pair = (
            await session.execute(
                select(Host, CalendarLink)
                .join(CalendarLink, CalendarLink.host_id == Host.id)
                .where(
                    Host.id == booking.host_ids[0],
                    Host.tenant_id == booking.tenant_id,
                    CalendarLink.tenant_id == booking.tenant_id,
                    CalendarLink.provider == "internal",
                    CalendarLink.status == "active",
                )
            )
        ).first()
        if pair is None:
            raise Problem(409, "zoom-unavailable", "Managed Zoom requires an active host")
        owner, internal = pair
        organizer = internal.id
        await queue_write(session, booking, owner, internal, "create")
    for host, target in targets:
        action = "copy" if organizer and target.id != organizer else "create"
        await queue_write(session, booking, host, target, action)


async def _retire(session: AsyncSession, booking: Booking, status: str, now: datetime) -> None:
    """A booking leaves the calendar: free its hosts' time, stop its reminders, queue the
    deletion of its external events."""
    booking.status = status
    booking.calendar_write = "none"
    if booking.location_kind in {"jitsi", "meet", "zoom_managed", *HOST_LINKS}:
        booking.location_detail = {
            k: v for k, v in (booking.location_detail or {}).items() if k != "url"
        }
    booking.version += 1
    await session.execute(
        update(HostBlock)
        .where(HostBlock.source == "booking", HostBlock.source_id == booking.id)
        .values(active=False)
    )
    await session.execute(
        update(Reminder)
        .where(
            Reminder.booking_id == booking.id,
            Reminder.status == "scheduled",
            Reminder.kind != "confirmation",
        )
        .values(status="skipped")
    )
    # A timed-out Google or Zoom insert may have succeeded without returning an ID.
    # Ask Core to reconcile it against the original stable request even then.
    attempted_links = await session.scalars(
        select(CalendarWrite.calendar_link_id)
        .join(CalendarLink, CalendarLink.id == CalendarWrite.calendar_link_id)
        .where(
            CalendarWrite.booking_id == booking.id,
            CalendarWrite.tenant_id == booking.tenant_id,
            CalendarLink.tenant_id == booking.tenant_id,
            CalendarLink.provider.in_(
                ["google", "internal"] if booking.location_kind == "zoom_managed" else ["google"]
            ),
            CalendarWrite.action.in_(("create", "copy")),
            CalendarWrite.attempts > 0,
        )
    )
    for link_id in set(booking.external_event_ids or {}) | set(attempted_links):
        link = await session.get(CalendarLink, link_id)
        host = await session.get(Host, link.host_id) if link else None
        if link and host and host.id in booking.host_ids and link.status in {"active", "error"}:
            await queue_write(session, booking, host, link, "delete")
    booking.updated_at = now


# --- reminders ---------------------------------------------------------------------------------


GUEST_CHANNELS = ("sms", "email")


def channel_chain(guest: Guest, preferred: Sequence[str]) -> list[str]:
    """Delivery order for one guest: their preference, then what their contacts allow. A foreign
    number is never texted (cost), an Iranian one is; e-mail is the last resort. Bale and Telegram
    are not for guests: a bot can only write to a chat the person opened with it."""
    chain: list[str] = []
    for ch in [*preferred, *guest.channels, "sms", "email"]:
        if ch in chain or ch not in GUEST_CHANNELS:
            continue
        if ch == "sms" and not (guest.phone_enc and guest.phone_is_iranian):
            continue
        if ch == "email" and not guest.email_enc:
            continue
        chain.append(ch)
    return chain


async def schedule_reminders(
    session: AsyncSession,
    booking: Booking,
    guest: Guest,
    guest_in: GuestInput,
    et: EventType,
    host: Host,
    now: datetime,
) -> list[datetime]:
    """The confirmation (now) and the reminders (default 24 h and 1 h before), in the guest's
    quiet hours rules; a late booking gets no reminders in the past (spec §3 "برنامه‌ی یادآوری")."""
    settings = await session.get(HostSettings, host.id)
    org = await session.get(OrgSettings, booking.tenant_id)
    offsets = tuple(
        (settings.reminder_offsets if settings else None)
        or (org.reminder_defaults if org else None)
        or quiet_hours.DEFAULT_OFFSETS
    )
    chain = channel_chain(guest, guest_in.channels)
    first = chain[0] if chain else "email"
    session.add(
        Reminder(
            id=new_id("rem"),
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            kind="confirmation",
            audience="guest",
            channel=first,
            offset_min=0,
            send_at=now,
            created_at=now,
        )
    )
    session.add(
        Reminder(
            id=new_id("rem"),
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            kind="confirmation",
            audience="host",
            channel="in_app",
            offset_min=0,
            send_at=now,
            created_at=now,
        )
    )
    out: list[datetime] = []
    for item in quiet_hours.plan(booking.start_at, offsets, now=now, tz=guest_in.time_zone):
        session.add(
            Reminder(
                id=new_id("rem"),
                tenant_id=booking.tenant_id,
                booking_id=booking.id,
                kind="reminder",
                audience="guest",
                channel=first,
                offset_min=item.offset_min,
                send_at=item.send_at,
                created_at=now,
            )
        )
        out.append(item.send_at)
    booking.ask_attendance_at = booking.end_at + ASK_AFTER
    return out


async def replan_reminders(session: AsyncSession, booking: Booking) -> None:
    """Rebuild the reminders after a change that did not create a new booking (reassignment)."""
    await session.execute(
        update(Reminder)
        .where(
            Reminder.booking_id == booking.id,
            Reminder.status == "scheduled",
            Reminder.kind == "reminder",
        )
        .values(status="skipped")
    )


# --- lookups ------------------------------------------------------------------------------------


async def by_manage_token(session: AsyncSession, token: str) -> tuple[Booking, Guest]:
    from vaght_api.services.common import bind_tenant, find_across_tenants

    guest = await find_across_tenants(
        session, select(Guest).where(Guest.manage_token_hash == hash_token(token))
    )
    if guest is None:
        raise not_found()
    await bind_tenant(session, guest.tenant_id)
    guest = await session.get(Guest, guest.id)
    booking = await session.get(Booking, guest.booking_id) if guest else None
    if booking is None or guest is None:
        raise not_found()
    return booking, guest


def guest_contact(guest: Guest) -> dict[str, str | None]:
    return {
        "phone": unseal(guest.tenant_id, guest.phone_enc),
        "email": unseal(guest.tenant_id, guest.email_enc),
    }


# --- reschedule / cancel ------------------------------------------------------------------------


def _cutoff_ok(booking: Booking, et: EventType, now: datetime) -> bool:
    cutoff = (booking.policy_snapshot or {}).get(
        "self_service_cutoff_min", et.self_service_cutoff_min
    )
    return booking.start_at - now >= timedelta(minutes=int(cutoff))


async def reschedule(
    session: AsyncSession,
    deps: Deps,
    booking: Booking,
    *,
    new_start: datetime,
    by: str,
    guest_time_zone: str | None = None,
    guest_calendar: str | None = None,
    guest_locale: str | None = None,
    actor_id: str | None = None,
    ignore_cutoff: bool = False,
    agent_run_id: str | None = None,
    approval_id: str | None = None,
    reason: str | None = None,
    now: datetime | None = None,
) -> Created:
    """A reschedule is a new booking in the chain; the old one becomes ``rescheduled``."""
    # A guest token lookup need not have taken a lock. Wait for in-flight calendar writes and
    # load their committed event IDs before replacing the booking or queuing any deletions.
    await session.refresh(booking, with_for_update=True)
    now = now or clock.now()
    if booking.status not in ACTIVE or booking.start_at <= now:
        raise invalid_transition(booking.status, "rescheduled")
    et = await session.get(EventType, booking.event_type_id)
    if et is None:
        raise not_found()
    if by in {"guest", "agent"}:
        if not ignore_cutoff and not _cutoff_ok(booking, et, now):
            raise Problem(409, "self-service-cutoff", "The self-service deadline has passed")
        if booking.reschedule_count >= RESCHEDULE_LIMIT:
            raise Problem(409, "reschedule-limit", "No more reschedules allowed")
    guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
    if guest is None:
        raise Problem(409, "guest-data-deleted", "The guest's data was deleted")
    contact = guest_contact(guest)
    link = (
        await session.get(SchedulingLink, booking.scheduling_link_id)
        if booking.scheduling_link_id
        else None
    )
    created = await create(
        session,
        deps,
        event_type=et,
        start=new_start,
        guest=GuestInput(
            guest.name or "",
            contact["phone"],
            contact["email"],
            guest_time_zone or booking.guest_time_zone,
            guest_locale or guest.locale,
            guest_calendar or booking.guest_calendar,
            list(guest.channels),
            guest.resana_user_id,
        ),
        answers=__import__("json").loads(unseal(guest.tenant_id, guest.answers_enc) or "{}"),
        duration_min=booking.duration_min,
        location_choice=booking.location_kind,
        source=booking.source,
        utm=booking.utm,
        link=None if link is None else link,
        previous=booking,
        agent_run_id=agent_run_id or booking.agent_run_id,
        approval_id=approval_id,
        external_ref=booking.external_ref,
        actor=by,
        actor_id=actor_id,
        host_actor=by == "host",
        now=now,
    )
    return created


async def cancel(
    session: AsyncSession,
    deps: Deps | None,
    booking: Booking,
    *,
    by: str,
    reason_code: str | None = None,
    actor_id: str | None = None,
    ignore_cutoff: bool = False,
    agent_run_id: str | None = None,
    approval_id: str | None = None,
    now: datetime | None = None,
) -> Booking:
    # See reschedule. A slow conference request can finish after the guest loaded the page.
    await session.refresh(booking, with_for_update=True)
    now = now or clock.now()
    if booking.status not in ACTIVE:
        raise invalid_transition(booking.status, "cancelled")
    et = await session.get(EventType, booking.event_type_id)
    if (
        by in {"guest", "agent"}
        and not ignore_cutoff
        and et is not None
        and not _cutoff_ok(booking, et, now)
    ):
        raise Problem(409, "self-service-cutoff", "The self-service deadline has passed")
    late = booking.start_at - now < LATE_CANCEL
    await _retire(session, booking, "cancelled", now)
    booking.cancelled_at = now
    booking.cancelled_by = by
    booking.cancel_reason_code = reason_code
    booking.late_cancel = late
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="cancelled",
            actor=by,
            actor_id=actor_id,
            agent_run_id=agent_run_id,
            approval_id=approval_id,
            at=now,
            data={"reason_code": reason_code, "late": late},
        )
    )
    publish(
        session,
        "vaght.booking.cancelled",
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        cancelled_by=by,
        reason_code=reason_code,
        late=late,
        external_ref=booking.external_ref,
    )
    from vaght_api.services.reminders import queue_message

    if by != "guest":
        await queue_message(session, booking, "cancelled", "guest", channel="sms")
    if reason_code == "unanswered":
        await queue_message(session, booking, "host_unanswered", "host")
    elif by != "host":
        await queue_message(session, booking, "host_cancelled", "host")
    from vaght_api.services.sohbat import cancel_room

    if booking.sohbat_session_id and deps is not None:
        await cancel_room(
            deps.settings,
            deps.platform,
            tenant_id=booking.tenant_id,
            session_id=booking.sohbat_session_id,
        )
    return booking


async def approve(
    session: AsyncSession,
    booking: Booking,
    settings: Settings,
    *,
    actor_id: str | None = None,
    now: datetime | None = None,
) -> None:
    """The host's yes: the booking is confirmed, written to the calendar and told to the guest."""
    from vaght_api.services.reminders import queue_message

    now = now or clock.now()
    if booking.status != "pending_approval":
        raise invalid_transition(booking.status, "confirmed")
    if booking.start_at <= now:
        raise Problem(409, "conflict", "The time of this request has passed")
    booking.status = "confirmed"
    booking.version += 1
    booking.updated_at = now
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="approved",
            actor="host",
            actor_id=actor_id,
            at=now,
            data={},
        )
    )
    await schedule_calendar_writes(session, booking, settings)
    first = await session.scalar(
        select(Reminder).where(
            Reminder.booking_id == booking.id,
            Reminder.kind == "confirmation",
            Reminder.audience == "guest",
        )
    )
    if first is not None and first.status == "scheduled":
        first.status = "skipped"  # the request notice was not sent yet: one message is enough
    await queue_message(
        session, booking, "approved", "guest", channel=first.channel if first else None
    )


async def close_unanswered(session: AsyncSession, now: datetime) -> int:
    """A request nobody answered before its start is closed, and the guest is told."""
    rows = (
        await session.scalars(
            select(Booking)
            .where(Booking.status == "pending_approval", Booking.start_at <= now)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for booking in rows:
        await cancel(
            session,
            None,
            booking,
            by="system",
            reason_code="unanswered",
            ignore_cutoff=True,
            now=now,
        )
    return len(rows)


# --- attendance ---------------------------------------------------------------------------------


async def confirm_attendance(
    session: AsyncSession, booking: Booking, now: datetime | None = None
) -> None:
    now = now or clock.now()
    if booking.status != "confirmed":
        raise invalid_transition(booking.status, "confirmed")
    if booking.attendance_confirmed_at is None:
        booking.attendance_confirmed_at = now
        session.add(
            BookingEvent(
                tenant_id=booking.tenant_id,
                booking_id=booking.id,
                type="attendance_confirmed",
                actor="guest",
                at=now,
                data={},
            )
        )


async def mark_no_show(
    session: AsyncSession,
    booking: Booking,
    *,
    party: str,
    by: str,
    actor_id: str | None = None,
    now: datetime | None = None,
) -> None:
    """From five minutes after the start until 48 hours after the end (spec §3)."""
    now = now or clock.now()
    if booking.status not in {"confirmed", "completed"}:
        raise invalid_transition(booking.status, "no_show")
    if now < booking.start_at + NO_SHOW_FROM or now > booking.end_at + NO_SHOW_UNTIL:
        raise Problem(409, "no-show-window", "Outside the window for marking a no-show")
    if not can_move(booking.status, "no_show"):
        raise invalid_transition(booking.status, "no_show")
    booking.status = "no_show"
    booking.no_show_party = party
    booking.no_show_at = now
    booking.version += 1
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="no_show",
            actor=by,
            actor_id=actor_id,
            at=now,
            data={"party": party},
        )
    )
    publish(
        session,
        "vaght.booking.no_show",
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        party=party,
        reverted=False,
        external_ref=booking.external_ref,
    )


async def revert_no_show(
    session: AsyncSession,
    booking: Booking,
    *,
    by: str,
    actor_id: str | None = None,
    now: datetime | None = None,
) -> None:
    now = now or clock.now()
    if booking.status != "no_show" or booking.no_show_party is None:
        raise invalid_transition(booking.status, "confirmed")
    if now > booking.end_at + NO_SHOW_UNTIL:
        raise Problem(409, "no-show-window", "The 48-hour window has passed")
    party = booking.no_show_party
    # Marking a no-show preserves any prior completion, including early host attestations.
    already_completed = booking.completed_at is not None
    booking.status = (
        "completed" if already_completed or now >= booking.end_at + COMPLETE_AFTER else "confirmed"
    )
    booking.no_show_party = None
    booking.no_show_at = None
    booking.version += 1
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="no_show_reverted",
            actor=by,
            actor_id=actor_id,
            at=now,
            data={"party": party},
        )
    )
    publish(
        session,
        "vaght.booking.no_show",
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        party=party,
        reverted=True,
        external_ref=booking.external_ref,
    )
    if booking.status == "completed" and not already_completed:
        booking.completed_at = now
        publish(
            session,
            "vaght.booking.completed",
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            event_type_id=booking.event_type_id,
            external_ref=booking.external_ref,
        )


async def complete(
    session: AsyncSession,
    booking: Booking,
    now: datetime | None = None,
    *,
    host_id: str | None = None,
) -> bool:
    """Hosts may attest from the start. Automatic completion waits two hours after the end."""
    now = now or clock.now()
    earliest = booking.start_at if host_id is not None else booking.end_at + COMPLETE_AFTER
    if booking.status != "confirmed" or now < earliest:
        return False
    booking.status = "completed"
    booking.completed_at = now
    booking.version += 1
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="completed",
            actor="host" if host_id is not None else "system",
            actor_id=host_id,
            at=now,
            data={},
        )
    )
    publish(
        session,
        "vaght.booking.completed",
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        event_type_id=booking.event_type_id,
        external_ref=booking.external_ref,
    )
    return True


# --- team reassignment --------------------------------------------------------------------------


async def coverage_options(
    session: AsyncSession,
    booking: Booking,
    et: EventType,
    from_host: str,
    reservations: ReservationStore | None,
    now: datetime,
) -> tuple[avail.Plan, dict[str, bool]]:
    """Only exchange a single pool seat. Host-bound rooms and calendar copies need a new invite."""
    link = (
        await session.get(SchedulingLink, booking.scheduling_link_id)
        if booking.scheduling_link_id
        else None
    )
    plan = await avail.plan_for(session, et, duration_min=booking.duration_min, link=link, now=now)
    pools = [p for p in plan.team.pools if any(m.host_id == from_host for m in p.members)]
    if (
        et.owner_kind != "team"
        or from_host not in booking.host_ids
        or from_host in plan.team.required
        or len(pools) != 1
        or booking.location_kind in {"meet", "zoom_managed", "sohbat", *HOST_LINKS}
        or booking.external_event_ids
        or booking.calendar_write != "none"
    ):
        return plan, {}
    pool = pools[0]
    held = await reservations.active(plan.host_ids, exclude_device=None) if reservations else []
    loaded = await avail.load_inputs(
        session,
        plan,
        Interval(booking.start_at - timedelta(days=1), booking.end_at + timedelta(days=1)),
        now=now,
        ignore_booking_id=booking.id,
        reservations=held,
        own_link_id=booking.scheduling_link_id,
    )
    rules = engine.Rules(
        plan.rules.duration_min,
        plan.rules.step_min,
        plan.rules.buffer_before,
        plan.rules.buffer_after,
        0,
        365,
    )
    options = {}
    for member in pool.members:
        candidate = member.host_id
        if candidate in booking.host_ids or candidate not in plan.hosts:
            continue
        single = engine.Team(required=(candidate,), pools=())
        options[candidate] = (
            plan.hosts[candidate].status == "active"
            and candidate not in loaded.stale_hosts
            and engine.assign(single, loaded.inputs, rules, booking.start_at, now=now) is not None
        )
    return plan, options


async def reassign(
    session: AsyncSession,
    deps: Deps,
    booking: Booking,
    *,
    from_host: str,
    to_host: str | None,
    by: str,
    actor_id: str | None = None,
    now: datetime | None = None,
) -> Booking | None:
    """Give ``from_host``'s place in the booking to ``to_host`` (or to whoever the pool picks).
    ``None`` when nobody is free: the caller asks the guest to pick another time."""
    now = now or clock.now()
    et = await session.get(EventType, booking.event_type_id)
    if et is None or booking.status not in ACTIVE:
        raise invalid_transition(booking.status, "reassigned")
    if from_host not in booking.host_ids or booking.start_at <= now or et.owner_kind != "team":
        raise Problem(409, "conflict", "The host or the booking has changed")
    if booking.duration_min not in et.durations:
        return None
    plan, options = await coverage_options(session, booking, et, from_host, deps.reservations, now)
    free = [h for h, allowed in options.items() if allowed and (to_host is None or h == to_host)]
    if not free:
        return None
    pool = next(p for p in plan.team.pools if any(m.host_id == free[0] for m in p.members))
    replacement = engine.pick(pool, free, {})[0]
    if by != "system":
        await external_recheck(session, deps, plan, [replacement], booking.start_at, booking.end_at)
    span = _block_range(booking.start_at, booking.end_at, et)
    try:
        async with session.begin_nested():
            # Release and replace in the same savepoint. An overlap must retain the old block.
            await session.execute(
                update(HostBlock)
                .where(
                    HostBlock.source == "booking",
                    HostBlock.source_id == booking.id,
                    HostBlock.host_id == from_host,
                )
                .values(active=False)
            )
            session.add(
                HostBlock(
                    tenant_id=booking.tenant_id,
                    host_id=replacement,
                    blocked=span,
                    source="booking",
                    source_id=booking.id,
                    active=True,
                )
            )
            await session.flush()
    except IntegrityError as exc:
        if _is_overlap(exc):
            return None
        raise
    booking.host_ids = [replacement if h == from_host else h for h in booking.host_ids]
    booking.version += 1
    booking.updated_at = now
    session.add(
        BookingEvent(
            tenant_id=booking.tenant_id,
            booking_id=booking.id,
            type="reassigned",
            actor=by,
            actor_id=actor_id,
            at=now,
            data={"from": from_host, "to": replacement},
        )
    )
    await _count_assignment(session, plan, [replacement], now)
    if booking.status == "confirmed":
        targets = await session.scalars(
            select(CalendarLink).where(
                CalendarLink.host_id == replacement,
                CalendarLink.tenant_id == booking.tenant_id,
                CalendarLink.write_target.is_(True),
                CalendarLink.status == "active",
                CalendarLink.provider != "internal",
            )
        )
        for target in targets:
            await queue_write(session, booking, plan.hosts[replacement], target, "create")
    return booking


_ = (keyed_hash, ProviderDown, when_text)
