"""Vaght's tools (spec §6 "ابزارهای MCP"). Each mirrors REST with the same scope and rules and
returns ids, times and display names: never a phone number, an e-mail address, a form answer, a
manage link or a payment link (spec §3 "شفافیت و حفاظت").

- ``find_availability``, ``list_bookings``, ``list_event_types`` are ``read``.
- ``create_scheduling_link`` is ``write``: it only makes a link and sends nothing (sending is a
  separate human or ``outward`` act); the hold limits still apply and the action is recorded.
- ``create_booking``, ``reschedule_booking`` and ``cancel_booking`` are ``outward``: an agent
  outside the user's autonomy limits gets ``pending_approval`` with a card that shows both time
  zones and exactly which of the user's data is shared, and nothing is booked. A paid meeting is
  ``requires_human``. The guest of a booking is always the user: booking for a third person is
  impossible.
"""

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.db import system_session, tenant_session
from vaght_api.domain import slots as engine
from vaght_api.domain.display import both_zones, when_text
from vaght_api.domain.statuses import ACTIVE
from vaght_api.domain.tokens import hash_token
from vaght_api.domain.tz import DAY, MIN, Interval, is_zone, zone
from vaght_api.errors import Problem
from vaght_api.mcp import (
    APPROVAL,
    Authority,
    ToolDeps,
    ToolError,
    arguments_of,
    authorize,
    count_call,
    from_argument,
    gate,
    records,
)
from vaght_api.mcp.actions import ACTIONS, HIDDEN, OURS, PERSON, WAITING
from vaght_api.mcp.registry import add_actions
from vaght_api.models.booking import Booking, EventType, Guest, SchedulingLink
from vaght_api.models.hosting import Host
from vaght_api.platform.models import PlatformUser
from vaght_api.security import Principal
from vaght_api.services import availability as avail
from vaght_api.services import bookings, links, public
from vaght_api.services.common import bind_tenant, find_across_tenants
from vaght_api.services.events import audit
from vaght_api.services.reminders import manage_url  # noqa: F401
from vaght_api.settings import get_settings

# name → (authority, scope); the README "API, MCP and events" table is generated from this.
CATALOG: dict[str, tuple[Authority, str]] = {
    "find_availability": (Authority.READ, "vaght.availability:read"),
    "create_booking": (Authority.OUTWARD, "vaght.bookings:write"),
    "reschedule_booking": (Authority.OUTWARD, "vaght.bookings:write"),
    "cancel_booking": (Authority.OUTWARD, "vaght.bookings:write"),
    "list_bookings": (Authority.READ, "vaght.bookings:read"),
    "list_event_types": (Authority.READ, "vaght.event_types:read"),
    "create_scheduling_link": (Authority.WRITE, "vaght.links:write"),
}
FIRST = tuple(CATALOG)  # the tools written in this file; the others call a page's route
CATALOG |= {action.name: (action.authority, action.scope) for action in ACTIONS}
# Resana's search over all products; records.py looks at the scope of each kind of record
CATALOG["search_records"] = (Authority.READ, "vaght.bookings:read")
# What an agent may hold: never a scope that still waits for the user's yes.
AGENT_SCOPES = {scope for _, scope in CATALOG.values()} - WAITING
# What an outside app may ask a person for.
OUTSIDE_SCOPES = AGENT_SCOPES - OURS
RELATIONS = ("member", "viewer")
LINK_TOKEN = re.compile(r"/l/([A-Za-z0-9]{16,64})")


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _when(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ToolError("validation-error", f"{value!r} is not an RFC 3339 time") from exc
    if parsed.tzinfo is None:
        raise ToolError("validation-error", "times need a time zone offset")
    return parsed.astimezone(UTC)


@asynccontextmanager
async def acting(
    ctx: Context, deps: ToolDeps, tool: str, *, tenant: str | None = None
) -> AsyncIterator[tuple[Principal, AsyncSession]]:
    """Authenticate like REST, rate limit per agent run and open a transaction. ``tenant`` is the
    organisation of the *target* (a host elsewhere); by default the caller's own."""
    principal = await authorize(ctx, deps, scope=CATALOG[tool][1], relations=RELATIONS)
    try:
        await count_call(deps, principal)
        async with tenant_session(deps.sessionmaker, tenant or principal.org_id or "") as session:
            yield principal, session
    except Problem as exc:
        raise ToolError(exc.slug, exc.detail or exc.title) from exc


def _booking_deps(deps: ToolDeps) -> bookings.Deps:
    return bookings.Deps(
        deps.settings or get_settings(), deps.platform, deps.gateway, deps.reservations
    )


async def _resolve(
    session: AsyncSession,
    *,
    username: str | None = None,
    event_slug: str | None = None,
    event_type_id: str | None = None,
    link_url: str | None = None,
) -> tuple[EventType, SchedulingLink | None]:
    """The event type a tool talks about, from a page address, an id or a candidate's link."""
    link = None
    if link_url:
        match = LINK_TOKEN.search(link_url)
        if match is None:
            raise ToolError("link-unavailable", "That is not a Vaght link")
        try:
            link = await links.by_token(session, match.group(1))
        except Problem as exc:
            raise ToolError(exc.slug, exc.title) from exc
        et = await session.get(EventType, link.event_type_id)
    elif event_type_id:
        et = await public.event_type_by_id(session, event_type_id)
    elif username:
        host = await public.host_by_username(session, username)
        if host is None or host.status != "active":
            raise ToolError("not-found", "No such page")
        stmt = select(EventType).where(EventType.host_id == host.id, EventType.status == "active")
        if event_slug:
            stmt = stmt.where(
                func.lower(EventType.slug) == event_slug.lower(), EventType.status != "archived"
            )
        et = (await session.scalars(stmt.order_by(EventType.created_at))).first()
    else:
        raise ToolError("validation-error", "give a link_url, an event_type_id or a username")
    if et is None or et.status == "archived":
        raise ToolError("not-found", "No such event type")
    return et, link


async def _tenant_of(
    deps: ToolDeps, *, username: str | None, event_type_id: str | None, link_url: str | None
) -> str:
    """Which organisation owns the target (no tenant is bound yet)."""
    async with system_session(deps.sessionmaker) as session:
        if link_url:
            match = LINK_TOKEN.search(link_url)
            if match is None:
                raise ToolError("link-unavailable", "That is not a Vaght link")
            link = await find_across_tenants(
                session,
                select(SchedulingLink).where(
                    SchedulingLink.token_hash == hash_token(match.group(1))
                ),
            )
            if link is None:
                raise ToolError(
                    "link-unavailable", "This link has expired, been used or been revoked"
                )
            return link.tenant_id
        if event_type_id:
            et = await session.scalar(select(EventType).where(EventType.id == event_type_id))
            if et is None:
                raise ToolError("not-found", "No such event type")
            return et.tenant_id
        if username:
            host = await session.scalar(
                select(Host).where(func.lower(Host.username) == username.lower())
            )
            if host is None:
                raise ToolError("not-found", "No such page")
            return host.tenant_id
    raise ToolError("validation-error", "give a link_url, an event_type_id or a username")


def _card(
    et: EventType,
    host_names: list[str],
    start: datetime,
    end: datetime,
    user: PlatformUser,
    host_tz: str,
    kind: str,
    shares: list[str],
    previous_start: datetime | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The approval card: who, what, when in both zones, how long, where, what is shared."""
    user_tz = user.timezone or "Asia/Tehran"
    card: dict[str, Any] = {
        "title": et.title,
        "host": host_names,
        "start_utc": _iso(start),
        "end_utc": _iso(end),
        "when_user": when_text(
            start, user_tz, "jalali" if user.locale == "fa" else "gregorian", user.locale
        ),
        "when_host": when_text(start, host_tz, "jalali", "fa"),
        "both": both_zones(start, host_tz, user_tz, user.locale),
        "duration_min": int((end - start).total_seconds() // 60),
        "location_kind": kind,
        "shares": shares,
    }
    if previous_start:
        card["was"] = _iso(previous_start)
    return {**card, **(extra or {})}


_ASK = {
    "create_booking": ("رزرو", "Book"),
    "reschedule_booking": ("تغییر زمان", "Move"),
    "cancel_booking": ("لغو", "Cancel"),
}
_SHARED = {"name": "نام", "phone": "موبایل", "email": "ایمیل", "answers": "پاسخ‌ها"}


def _words(tool: str, card: dict[str, Any], locale: str) -> str:
    """The card as one sentence: Core shows it to the person next to the arguments themselves."""
    fa = locale != "en"
    hosts = ("، " if fa else ", ").join(h for h in card["host"] if h)
    parts = [
        f"{_ASK[tool][0]} «{card['title']}»" if fa else f'{_ASK[tool][1]} "{card["title"]}"',
        *([f"با {hosts}" if fa else f"with {hosts}"] if hosts else []),
        card["both"],
        f"{card['duration_min']} دقیقه" if fa else f"{card['duration_min']} minutes",
    ]
    if card["shares"]:
        shown = [_SHARED[s] for s in card["shares"]] if fa else card["shares"]
        parts.append(
            f"میزبان می‌بیند: {'، '.join(shown)}" if fa else f"the host sees: {', '.join(shown)}"
        )
    if card.get("late"):
        parts.append("لغو دیرهنگام" if fa else "a late cancellation")
    return " · ".join(parts)


SLOTS = 300  # free times in one answer


def register(server: MCPServer[Any], tool_deps: ToolDeps) -> None:
    add_actions(server, tool_deps, ACTIONS, HIDDEN, PERSON, OURS)

    @server.tool(
        name="search_records",
        description=(
            "Search meetings (by title, guest or reference) and meeting types "
            "that this person may open. Every word of q must occur. total counts all of them; url opens the record."
        ),
    )
    async def search_records(
        ctx: Context,
        q: Annotated[str, Field(min_length=2, max_length=80)],
        limit: Annotated[int, Field(ge=1, le=20)] = 6,
    ) -> dict[str, Any]:
        return await records.search(ctx, tool_deps, q, limit)

    @server.tool(
        name="find_availability",
        description=(
            "Free times of a host page, an event type, a candidate's one-time link or a panel, in the "
            "given time zone (default: the user's). target: {username, event_slug} | {event_type_id} | "
            "{link_url}. At most 31 days. intersect_with_my_calendar keeps only times the user is free "
            "in the calendars they connected in Vaght. Never says why a time is missing. At most 300 times "
            "in one answer: 'shown' says how many there are, and from=more_from gives the next ones."
        ),
    )
    @from_argument
    async def find_availability(
        ctx: Context,
        target: dict[str, str],
        from_: Annotated[str, Field(alias="from")],
        to: str,
        tz: str | None = None,
        duration_min: int | None = None,
        intersect_with_my_calendar: bool = False,
    ) -> dict[str, Any]:
        principal = await authorize(
            ctx, tool_deps, scope=CATALOG["find_availability"][1], relations=RELATIONS
        )
        user = await tool_deps.platform.get_user(principal.sub)
        zone_name = tz or user.timezone or "Asia/Tehran"
        if not is_zone(zone_name):
            raise ToolError("validation-error", "tz is not an IANA time zone")
        lo, hi = _when(from_), _when(to)
        if hi <= lo or hi - lo > timedelta(days=31):
            raise ToolError("validation-error", "the range is at most 31 days")
        tenant = await _tenant_of(
            tool_deps,
            username=target.get("username"),
            event_type_id=target.get("event_type_id"),
            link_url=target.get("link_url"),
        )
        async with acting(ctx, tool_deps, "find_availability", tenant=tenant) as (_, session):
            et, link = await _resolve(
                session,
                username=target.get("username"),
                event_slug=target.get("event_slug"),
                event_type_id=target.get("event_type_id"),
                link_url=target.get("link_url"),
            )
            try:
                plan = await avail.plan_for(session, et, duration_min=duration_min, link=link)
                held = (
                    await tool_deps.reservations.active(plan.host_ids, exclude_device=None)
                    if tool_deps.reservations
                    else []
                )
                slots, loaded = await avail.compute(
                    session,
                    plan,
                    Interval(lo, hi),
                    own_link_id=link.id if link else None,
                    reservations=held,
                )
            except Problem as exc:
                raise ToolError(exc.slug, exc.detail or exc.title) from exc
            host_tz = next(iter(loaded.inputs.values())).tz if loaded.inputs else zone_name
            warnings: list[str] = []
            if intersect_with_my_calendar:
                mine = await _my_busy(tool_deps, principal, lo, hi, warnings)
                slots = [
                    s for s in slots if not any(b.overlaps(Interval(s.start, s.end)) for b in mine)
                ]
            start_next = None
            if not slots:
                later, _ = await avail.compute(
                    session,
                    plan,
                    Interval(hi, hi + timedelta(days=40)),
                    own_link_id=link.id if link else None,
                )
                start_next = _iso(later[0].start) if later else None
            return {
                "event_type_id": et.id,
                "title": et.title,
                "duration_min": plan.rules.duration_min,
                "tz": zone_name,
                "host_time_zone": host_tz,
                "stale": loaded.stale,
                "warnings": warnings,
                "slots": [public.slot_out(s, zone_name, host_tz) for s in slots[:SLOTS]],
                "shown": f"{min(len(slots), SLOTS)} of {len(slots)}",
                "more_from": _iso(slots[SLOTS].start) if len(slots) > SLOTS else None,
                "next_available": start_next,
            }

    @server.tool(
        name="create_booking",
        description=(
            "Book a time for THE USER (never a third person): event_type_id or link_url, a start taken from "
            "find_availability, answers to the page's questions only from data the user gave. Outward: may "
            "return pending_approval with a card; a paid meeting returns requires_human. The manage link and "
            "contacts are never returned."
        ),
    )
    async def create_booking(
        ctx: Context,
        start: str,
        event_type_id: str | None = None,
        link_url: str | None = None,
        answers: dict[str, Any] | None = None,
        location_choice: str | None = None,
        note: str | None = None,
        duration_min: int | None = None,
        external_ref: Annotated[
            str | None, Field(max_length=120, description="Where this meeting sits in your system")
        ] = None,
    ) -> dict[str, Any]:
        principal = await authorize(
            ctx, tool_deps, scope=CATALOG["create_booking"][1], relations=RELATIONS
        )
        when = _when(start)
        tenant = await _tenant_of(
            tool_deps, username=None, event_type_id=event_type_id, link_url=link_url
        )
        user = await tool_deps.platform.get_user(principal.sub)
        async with acting(ctx, tool_deps, "create_booking", tenant=tenant) as (_, session):
            et, link = await _resolve(session, event_type_id=event_type_id, link_url=link_url)
            if not et.allow_agent_bookings:
                raise ToolError(
                    "agent-bookings-disabled",
                    "Booking through an assistant is turned off for this meeting type",
                )
            if et.price:
                return {
                    "status": "requires_human",
                    "draft_id": f"draft_{et.id}",
                    "reason": "paid meeting",
                }
            host = await session.get(Host, et.host_id) if et.host_id else None
            # what the person would not see decided for them: the length and the place
            if duration_min is None and len(et.durations) > 1:
                raise ToolError(
                    "validation-error",
                    f"This meeting is offered in {et.durations} minutes: ask which, send duration_min",
                )
            kinds = [str(loc["kind"]) for loc in et.locations]
            if location_choice is None and len(kinds) > 1:
                raise ToolError(
                    "validation-error",
                    f"This meeting can be held at {kinds}: ask which, send location_choice",
                )
            try:
                plan = await avail.plan_for(session, et, duration_min=duration_min, link=link)
                place, _ = bookings.pick_location(et, location_choice, [])
            except Problem as exc:
                raise ToolError(exc.slug, exc.detail or exc.title) from exc
            names = (
                [h.display_name for h in plan.hosts.values()] if et.kind != "round_robin" else []
            )
            shares = (
                ["name"]
                + (["phone"] if user.phone else [])
                + (["email"] if user.email else [])
                + (["answers"] if answers else [])
            )
            pending = await gate(
                tool_deps,
                principal,
                authority=Authority.OUTWARD,
                action="vaght.create_booking",
                arguments=arguments_of(ctx),
                summary=_words(
                    "create_booking",
                    _card(
                        et,
                        names or ([host.display_name] if host else []),
                        when,
                        when + plan.rules.duration_min * MIN,
                        user,
                        host.time_zone if host else "Asia/Tehran",
                        place,
                        shares,
                    ),
                    user.locale,
                ),
            )
            if pending is not None:
                return pending
            tool_deps_b = _booking_deps(tool_deps)
            created = await bookings.create(
                session,
                tool_deps_b,
                event_type=et,
                start=when,
                duration_min=duration_min,
                guest=bookings.GuestInput(
                    user.name,
                    user.phone,
                    user.email,
                    user.timezone or "Asia/Tehran",
                    user.locale,
                    None,
                    [],
                    principal.sub,
                ),
                answers=answers or {},
                location_choice=location_choice,
                source="mcp",
                link=link,
                external_ref=external_ref,
                agent_run_id=principal.run_id or principal.agent,
                approval_id=APPROVAL.get(),
                actor="agent",
                actor_id=principal.agent,
            )
            if tool_deps.cache:
                tool_deps.cache.invalidate()
            audit(
                session,
                principal,
                tenant_id=tenant,
                action="booking.created",
                target=created.booking.id,
                details={
                    "source": "mcp",
                    "approval_id": APPROVAL.get(),
                    "external_ref": external_ref,
                },
            )
            b = created.booking
            return {
                "status": "booked",
                "booking_id": b.id,
                "booking_status": b.status,
                "start": _iso(b.start_at),
                "end": _iso(b.end_at),
                "display": public.display_for(b, created.hosts[0], user.locale),
                "external_ref": b.external_ref,
            }

    @server.tool(
        name="reschedule_booking",
        description="Move one of the user's bookings (as guest or as host) to new_start. Outward: needs approval outside the user's autonomy limits.",
    )
    async def reschedule_booking(
        ctx: Context, booking_id: str, new_start: str, reason: str | None = None
    ) -> dict[str, Any]:
        principal = await authorize(
            ctx, tool_deps, scope=CATALOG["reschedule_booking"][1], relations=RELATIONS
        )
        when = _when(new_start)
        user = await tool_deps.platform.get_user(principal.sub)
        found = await _my_booking(tool_deps, principal, booking_id)
        async with acting(ctx, tool_deps, "reschedule_booking", tenant=found["tenant"]) as (
            _,
            session,
        ):
            booking = await session.get(Booking, booking_id, with_for_update=True)
            et = await session.get(EventType, booking.event_type_id) if booking else None
            if booking is None or et is None:
                raise ToolError("not-found", "No such booking")
            host = await session.get(Host, booking.host_ids[0])
            card = _card(
                et,
                [host.display_name if host else ""],
                when,
                when + booking.duration_min * MIN,
                user,
                host.time_zone if host else "Asia/Tehran",
                booking.location_kind,
                [],
                previous_start=booking.start_at,
                extra={
                    "notified": ["guest", "host"],
                    "hours_left": round((booking.start_at - clock.now()).total_seconds() / 3600, 1),
                },
            )
            pending = await gate(
                tool_deps,
                principal,
                authority=Authority.OUTWARD,
                action="vaght.reschedule_booking",
                arguments=arguments_of(ctx),
                summary=_words("reschedule_booking", card, user.locale),
            )
            if pending is not None:
                return pending
            by = "agent" if found["role"] == "guest" else "host"
            try:
                created = await bookings.reschedule(
                    session,
                    _booking_deps(tool_deps),
                    booking,
                    new_start=when,
                    by=by,
                    actor_id=principal.agent or principal.sub,
                    agent_run_id=principal.run_id or principal.agent,
                    approval_id=APPROVAL.get(),
                )
            except Problem as exc:
                raise ToolError(exc.slug, exc.detail or exc.title) from exc
            if tool_deps.cache:
                tool_deps.cache.invalidate()
            b = created.booking
            return {
                "status": "rescheduled",
                "booking_id": b.id,
                "previous_booking_id": booking_id,
                "start": _iso(b.start_at),
                "end": _iso(b.end_at),
                "display": public.display_for(b, created.hosts[0], user.locale),
                "external_ref": b.external_ref,
            }

    @server.tool(
        name="cancel_booking",
        description="Cancel one of the user's bookings with a reason_code (conflict, no_longer_needed, illness, other). Outward; a cancellation that destroys somebody's payment is requires_human.",
    )
    async def cancel_booking(
        ctx: Context,
        booking_id: str,
        reason_code: Literal["conflict", "no_longer_needed", "illness", "other"],
        message: str | None = None,
    ) -> dict[str, Any]:
        principal = await authorize(
            ctx, tool_deps, scope=CATALOG["cancel_booking"][1], relations=RELATIONS
        )
        user = await tool_deps.platform.get_user(principal.sub)
        found = await _my_booking(tool_deps, principal, booking_id)
        async with acting(ctx, tool_deps, "cancel_booking", tenant=found["tenant"]) as (_, session):
            booking = await session.get(Booking, booking_id, with_for_update=True)
            et = await session.get(EventType, booking.event_type_id) if booking else None
            if booking is None or et is None:
                raise ToolError("not-found", "No such booking")
            if et.price:
                return {
                    "status": "requires_human",
                    "draft_id": f"draft_{booking.id}",
                    "reason": "a paid meeting",
                }
            host = await session.get(Host, booking.host_ids[0])
            late = booking.start_at - clock.now() < bookings.LATE_CANCEL
            card = _card(
                et,
                [host.display_name if host else ""],
                booking.start_at,
                booking.end_at,
                user,
                host.time_zone if host else "Asia/Tehran",
                booking.location_kind,
                [],
                extra={"late": late, "reason_code": reason_code, "notified": ["guest", "host"]},
            )
            pending = await gate(
                tool_deps,
                principal,
                authority=Authority.OUTWARD,
                action="vaght.cancel_booking",
                arguments=arguments_of(ctx),
                summary=_words("cancel_booking", card, user.locale),
            )
            if pending is not None:
                return pending
            by = "agent" if found["role"] == "guest" else "host"
            try:
                await bookings.cancel(
                    session,
                    _booking_deps(tool_deps),
                    booking,
                    by=by,
                    reason_code=reason_code,
                    actor_id=principal.agent or principal.sub,
                    agent_run_id=principal.run_id or principal.agent,
                    approval_id=APPROVAL.get(),
                )
            except Problem as exc:
                raise ToolError(exc.slug, exc.detail or exc.title) from exc
            if tool_deps.cache:
                tool_deps.cache.invalidate()
            return {
                "status": "cancelled",
                "booking_id": booking.id,
                "late": late,
                "external_ref": booking.external_ref,
            }

    @server.tool(
        name="list_bookings",
        description=(
            "The user's upcoming or past meetings as guest, as host or both (default 30 days ahead, active "
            "statuses). No phone, e-mail or form answers; external_ref comes back unchanged. 'shown' says how "
            "many of how many are in the answer; page=2 gives the next ones."
        ),
    )
    @from_argument
    async def list_bookings(
        ctx: Context,
        role: Literal["guest", "host", "both"] = "both",
        from_: Annotated[str | None, Field(alias="from")] = None,
        to: str | None = None,
        status: list[str] | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> dict[str, Any]:
        principal = await authorize(
            ctx, tool_deps, scope=CATALOG["list_bookings"][1], relations=RELATIONS
        )
        lo = _when(from_) if from_ else clock.now() - timedelta(hours=2)
        hi = _when(to) if to else clock.now() + timedelta(days=30)
        wanted = status or sorted(ACTIVE)
        items: list[dict[str, Any]] = []
        total = 0

        async def upto(session: AsyncSession, stmt: Select[Booking]) -> Sequence[Booking]:
            nonlocal total
            stmt = stmt.where(
                Booking.start_at >= lo, Booking.start_at < hi, Booking.status.in_(wanted)
            )
            total += await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            ordered = stmt.order_by(Booking.start_at, Booking.id).limit(page * limit)
            return (await session.scalars(ordered)).all()

        async with system_session(tool_deps.sessionmaker) as session:
            if role in {"guest", "both"}:
                mine_as_guest = select(Booking).join(Guest, Guest.booking_id == Booking.id)
                for b in await upto(
                    session, mine_as_guest.where(Guest.resana_user_id == principal.sub)
                ):
                    et = await session.get(EventType, b.event_type_id)
                    host = await session.get(Host, b.host_ids[0])
                    items.append(_listed(b, et, host.display_name if host else "", "guest"))
            if role in {"host", "both"} and principal.org_id:
                mine = await session.scalar(
                    select(Host).where(
                        Host.user_id == principal.sub, Host.tenant_id == principal.org_id
                    )
                )
                if mine is not None:
                    for b in await upto(
                        session, select(Booking).where(Booking.host_ids.contains([mine.id]))
                    ):
                        et = await session.get(EventType, b.event_type_id)
                        guest = await session.scalar(select(Guest).where(Guest.booking_id == b.id))
                        items.append(
                            _listed(
                                b,
                                et,
                                (guest.name if guest and guest.name else "مهمان حذف‌شده"),
                                "host",
                            )
                        )
        items.sort(key=lambda i: (i["start"], i["booking_id"], i["role"]))
        first = (page - 1) * limit
        rows = items[first : first + limit]
        return {
            "items": rows,
            "shown": f"{first + 1 if rows else 0}-{first + len(rows)} of {total}",
            "next_page": page + 1 if first + limit < total else None,
        }

    @server.tool(
        name="list_event_types",
        description="Meeting types (event types) somebody else offers to book, by username, org_slug or link_url. For the person's own meeting types call list_my_event_types. Returns id, title, durations, location kinds, whether a phone code is needed, whether it is paid and whether assistants may book it. Hidden types appear only for their own link.",
    )
    async def list_event_types(
        ctx: Context,
        username: str | None = None,
        org_slug: str | None = None,
        link_url: str | None = None,
    ) -> dict[str, Any]:
        principal = await authorize(
            ctx, tool_deps, scope=CATALOG["list_event_types"][1], relations=RELATIONS
        )
        del principal
        async with system_session(tool_deps.sessionmaker) as session:
            items: list[EventType] = []
            if link_url:
                match = LINK_TOKEN.search(link_url)
                digest = hash_token(match.group(1)) if match else ""
                link = (
                    await find_across_tenants(
                        session, select(SchedulingLink).where(SchedulingLink.token_hash == digest)
                    )
                    if match
                    else None
                )
                if link is None:
                    raise ToolError(
                        "link-unavailable", "This link has expired, been used or been revoked"
                    )
                await bind_tenant(session, link.tenant_id)
                et = await session.get(EventType, link.event_type_id)
                items = [et] if et and et.status != "archived" else []
            elif username:
                host = await public.host_by_username(session, username)
                if host is None or host.status != "active":
                    raise ToolError("not-found", "No such page")
                items = list(
                    (
                        await session.scalars(
                            select(EventType)
                            .where(EventType.host_id == host.id, EventType.status == "active")
                            .order_by(EventType.created_at)
                        )
                    ).all()
                )
            elif org_slug:
                org = await public.org_by_slug(session, org_slug)
                if org is None:
                    raise ToolError("not-found", "No such team")
                items = list(
                    (
                        await session.scalars(
                            select(EventType).where(
                                EventType.tenant_id == org.tenant_id,
                                EventType.owner_kind == "team",
                                EventType.status == "active",
                            )
                        )
                    ).all()
                )
            else:
                raise ToolError(
                    "validation-error",
                    "Give a username, an org_slug or a link_url of the page to book on. "
                    "The person's own meeting types are in list_my_event_types.",
                )
            return {
                "event_types": [
                    {
                        "id": e.id,
                        "title": e.title,
                        "durations": e.durations,
                        "location_kinds": [loc["kind"] for loc in e.locations],
                        "requires_otp": e.require_phone_otp,
                        "paid": bool(e.price),
                        "allow_agent_bookings": e.allow_agent_bookings,
                        "kind": e.kind,
                    }
                    for e in items
                ]
            }

    @server.tool(
        name="create_scheduling_link",
        description=(
            "Make a one-time link for a candidate (event_type_id of the user's own or a team they coordinate), "
            "optionally with up to 3 held times (holds: {count, ttl_hours<=72}). Returns the candidate's "
            "booking URL; it is NOT sent. external_ref (where the link sits in your system) comes back "
            "unchanged on the booking and on every event about it."
        ),
    )
    async def create_scheduling_link(
        ctx: Context,
        event_type_id: str,
        prefill: dict[str, str] | None = None,
        holds: dict[str, int] | None = None,
        expires_in_days: int = 7,
        max_uses: int = 1,
        external_ref: str | None = None,
    ) -> dict[str, Any]:
        async with acting(ctx, tool_deps, "create_scheduling_link") as (principal, session):
            et = await session.get(EventType, event_type_id)
            if et is None:
                raise ToolError("not-found", "No such event type")
            roles = await _roles(tool_deps, principal)
            mine = await session.scalar(
                select(Host).where(
                    Host.user_id == principal.sub, Host.tenant_id == principal.org_id
                )
            )
            own = et.owner_kind == "host" and mine is not None and mine.id == et.host_id
            coordinates = et.owner_kind == "team" and (
                bool({"owner", "admin", "recruiter"} & roles) or principal.sub in et.coordinator_ids
            )
            if not (own or coordinates):
                raise ToolError(
                    "forbidden",
                    "Only the owner or a coordinator can make links for this event type",
                )
            h = holds or {}
            try:
                made = await links.create_link(
                    session,
                    event_type=et,
                    created_by=f"agent:{principal.agent}" if principal.agent else principal.sub,
                    prefill=prefill,
                    hold_count=int(h.get("count", 0)),
                    hold_ttl_hours=int(h.get("ttl_hours", 24)),
                    max_uses=max_uses,
                    expires_in_days=expires_in_days,
                    external_ref=external_ref,
                    source="mcp",
                    agent_run_id=principal.run_id or principal.agent,
                )
            except Problem as exc:
                raise ToolError(exc.slug, exc.detail or exc.title) from exc
            audit(
                session,
                principal,
                tenant_id=principal.org_id,
                action="link.created",
                target=made.link.id,
                details={"source": "mcp", "external_ref": external_ref},
            )
            if tool_deps.cache:
                tool_deps.cache.invalidate()
            return {
                "link_id": made.link.id,
                "url": made.url,
                "expires_at": _iso(made.link.expires_at),
                "max_uses": made.link.max_uses,
                "external_ref": external_ref,
                "holds": [
                    {
                        "id": hd.id,
                        "start": _iso(hd.start_at),
                        "end": _iso(hd.end_at),
                        "expires_at": _iso(hd.expires_at),
                    }
                    for hd in made.holds
                ],
            }


def _listed(b: Booking, et: EventType | None, counterpart: str, role: str) -> dict[str, Any]:
    return {
        "booking_id": b.id,
        "event_type_title": et.title if et else "",
        "start": _iso(b.start_at),
        "end": _iso(b.end_at),
        "status": b.status,
        "counterpart_display_name": counterpart,
        "role": role,
        "location_kind": b.location_kind,
        "external_ref": b.external_ref,
    }


async def _roles(deps: ToolDeps, principal: Principal) -> set[str]:
    from vaght_api.access import core_roles

    return await core_roles(deps.platform, principal)


async def _my_booking(deps: ToolDeps, principal: Principal, booking_id: str) -> dict[str, str]:
    """Is this booking the user's (as its guest, or as one of its hosts)? Which organisation holds it?"""
    async with system_session(deps.sessionmaker) as session:
        booking = await session.scalar(select(Booking).where(Booking.id == booking_id))
        if booking is None:
            raise ToolError("not-found", "No such booking")
        guest = await session.scalar(select(Guest).where(Guest.booking_id == booking.id))
        if guest is not None and guest.resana_user_id == principal.sub:
            return {"role": "guest", "tenant": booking.tenant_id}
        hosts = (
            await session.scalars(
                select(Host).where(Host.id.in_(booking.host_ids), Host.user_id == principal.sub)
            )
        ).all()
        if hosts:
            return {"role": "host", "tenant": booking.tenant_id}
    raise ToolError("not-found", "No such booking")


async def _my_busy(
    deps: ToolDeps, principal: Principal, lo: datetime, hi: datetime, warnings: list[str]
) -> list[Interval]:
    """Busy time of the calendars *the user* connected in Vaght (their own host, their own org);
    nobody else's. No calendar connected: a warning, and the times are returned unfiltered."""
    from vaght_api.models.hosting import BusyInterval, CalendarLink
    from vaght_api.services.availability import _range

    out: list[Interval] = []
    async with system_session(deps.sessionmaker) as session:
        links_ = (
            await session.scalars(
                select(CalendarLink)
                .join(Host, Host.id == CalendarLink.host_id)
                .where(
                    Host.user_id == principal.sub,
                    CalendarLink.check_conflicts.is_(True),
                    CalendarLink.status == "active",
                )
            )
        ).all()
        real = [link for link in links_ if link.provider != "internal"]
        if not real:
            warnings.append("my_calendar_not_connected")
        ids = [link.id for link in links_]
        if ids:
            from sqlalchemy.dialects.postgresql import Range

            rows = (
                await session.scalars(
                    select(BusyInterval.during).where(
                        BusyInterval.calendar_link_id.in_(ids),
                        BusyInterval.during.overlaps(Range(lo, hi)),
                    )
                )
            ).all()
            out = [_range(r) for r in rows]
    return out


_ = (DAY, engine, date, zone, tenant_session)
