"""Reactions to Core events (spec §9 "رویدادهای مصرفی").

Every handler runs in a system session after its CloudEvent id was recorded in ``processed_events``,
so a redelivered event changes nothing twice; handlers bind the organisation of the rows they touch.
"""

from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain.statuses import ACTIVE
from vaght_api.events.consumer import Handler
from vaght_api.models.booking import Booking, EventType, Guest, Pool, PoolMember, Reminder
from vaght_api.models.hosting import CalendarLink, Host
from vaght_api.platform import Platform
from vaght_api.services import bookings, plans, privacy
from vaght_api.services.calendars import mark_revoked, open_notice
from vaght_api.services.common import bind_tenant
from vaght_api.services.reminders import queue_message
from vaght_api.settings import get_settings

log = structlog.get_logger()

TOPICS = [
    "core.dsr",
    "core.consent",
    "core.user",
    "core.member",
    "core.message",
    "core.entitlement",
    "core.connection",
    "core.calendar",
    "core.org",
    "core.product",
    "core.approval",
]


def _org(event: dict[str, Any]) -> str | None:
    org = event.get("tenantid") or event.get("data", {}).get("org_id")
    return str(org) if org else None


async def _affected_calendars(
    session: AsyncSession, event: dict[str, Any], *, active_only: bool
) -> list[CalendarLink]:
    """Older events omit the tenant. Never treat a missing id as a local calendar."""
    data = event["data"]
    connection_id = data.get("connection_id")
    if not isinstance(connection_id, str) or not connection_id.strip():
        return []
    org_id = _org(event)
    if data.get("org_id") and data["org_id"] != org_id:
        return []
    stmt = select(CalendarLink).where(
        CalendarLink.connection_id == connection_id,
        CalendarLink.status == "active" if active_only else CalendarLink.status != "revoked",
    )
    if org_id:
        stmt = stmt.where(CalendarLink.tenant_id == org_id)
    return list(await session.scalars(stmt))


async def on_connection_revoked(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """Stop syncing that calendar, drop its busy cache (within the hour: here at once) and tell the host."""
    for link in await _affected_calendars(session, event, active_only=False):
        await bind_tenant(session, link.tenant_id)
        await mark_revoked(session, link, "connection_revoked")


async def on_sync_failed(session: AsyncSession, platform: Platform, event: dict[str, Any]) -> None:
    for link in await _affected_calendars(session, event, active_only=True):
        await bind_tenant(session, link.tenant_id)
        link.status = "error"
        link.last_error = "connection.failed"
        link.error_since = link.error_since or clock.now()
        await open_notice(
            session,
            link.tenant_id,
            link.host_id,
            "calendar_down",
            link.id,
            {"calendar_link_id": link.id},
        )


async def on_calendar_changed(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """An event of Core's calendar was made, moved or cancelled by another product: read the
    busy time of the organisation's Resana calendars now instead of in five minutes. What Vaght
    wrote itself changes nothing it does not already know."""
    data = event["data"]
    org_id = _org(event)
    if not org_id or data.get("product") == "vaght":
        return
    await bind_tenant(session, org_id)
    await session.execute(
        update(CalendarLink)
        .where(
            CalendarLink.tenant_id == org_id,
            CalendarLink.provider == "resana",
            CalendarLink.status == "active",
        )
        .values(next_poll_at=clock.now())
    )


async def on_org_inactive(session: AsyncSession, platform: Platform, event: dict[str, Any]) -> None:
    """The organisation was closed or uninstalled Vaght: its booking pages stop taking bookings
    (``uninstalled``, so a page somebody hid stays hidden after a reinstall); rows stay for the
    retention periods and a DSR (spec §5 "نگه‌داری و حذف داده")."""
    org_id = event["data"].get("org_id") or _org(event)
    if not org_id:
        return
    # every product's uninstall is on this topic; only Vaght's own closes its pages
    if event.get("type") == "core.product.uninstalled" and event["data"].get("product") != "vaght":
        return
    await bind_tenant(session, org_id)
    await session.execute(
        update(Host)
        .where(Host.tenant_id == org_id, Host.status == "active")
        .values(status="uninstalled")
    )
    log.info("org_inactive", org_id=org_id, type=event.get("type"))


async def on_product_installed(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """Vaght was installed again for an organisation: the pages the uninstall closed come
    back; those of removed members or hidden by their owner do not."""
    org_id = event["data"].get("org_id") or _org(event)
    if not org_id or event["data"].get("product") != "vaght":
        return
    await bind_tenant(session, org_id)
    await session.execute(
        update(Host)
        .where(Host.tenant_id == org_id, Host.status == "uninstalled")
        .values(status="active")
    )


async def on_approval_decided(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """Core's gateway carries out an approved tool call itself and settles the approval; a
    rejected, expired or cancelled one never held a slot, so there is nothing to release."""
    data = event["data"]
    if data.get("product") == "vaght":
        log.info(
            "approval_decided", approval_id=data.get("approval_id"), decision=data.get("decision")
        )


async def on_member_removed(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """Leaves the pools; future team bookings go to a free member, else the guest is asked to move."""
    data = event["data"]
    org_id, user_id = data.get("org_id") or _org(event), data.get("user_id")
    if not org_id or not user_id:
        return
    await bind_tenant(session, org_id)
    host = await session.scalar(
        select(Host).where(Host.user_id == user_id, Host.tenant_id == org_id)
    )
    if host is None:
        return
    host.status = "hidden"
    deps = bookings.Deps(get_settings(), platform, None, None)  # type: ignore[arg-type]
    team_types = (
        await session.scalars(
            select(EventType.id).where(
                EventType.tenant_id == org_id, EventType.owner_kind == "team"
            )
        )
    ).all()
    upcoming = (
        (
            await session.scalars(
                select(Booking).where(
                    Booking.host_ids.contains([host.id]),
                    Booking.status.in_(tuple(ACTIVE)),
                    Booking.start_at > clock.now(),
                    Booking.event_type_id.in_(list(team_types) or [""]),
                )
            )
        ).all()
        if team_types
        else []
    )
    for booking in upcoming:
        moved = await bookings.reassign(
            session, deps, booking, from_host=host.id, to_host=None, by="system"
        )
        if moved is None:
            await queue_message(session, booking, "reschedule_request", "guest", channel="sms")
        else:
            await queue_message(session, booking, "reassigned", "guest", channel="sms")
    for pool in (
        await session.scalars(select(PoolMember).where(PoolMember.host_id == host.id))
    ).all():
        await session.delete(pool)


async def on_user_deleted(session: AsyncSession, platform: Platform, event: dict[str, Any]) -> None:
    user_id = event["data"].get("user_id")
    if user_id:
        await privacy.erase_person(session, str(user_id), [], [])


async def on_dsr_requested(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    outcome = await privacy.handle_dsr(session, platform, event["data"])
    if outcome != "ignored":
        log.info("dsr_handled", dsr_id=event["data"]["dsr_id"], outcome=outcome)


async def on_entitlement_changed(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """A plan went down: nothing is deleted. Extra event types become ``hidden``, extra calendars
    stop being a source of busy time, pools turn read-only (spec §3 "کاهش پلن")."""
    org_id = event["data"].get("org_id") or _org(event)
    if not org_id:
        return
    await bind_tenant(session, org_id)
    ent = await plans.entitlements(platform, org_id)
    if ent is None:
        return
    for host in (await session.scalars(select(Host).where(Host.tenant_id == org_id))).all():
        limit = plans.limit_of(ent, "event_types")
        if limit >= 0:
            types = (
                await session.scalars(
                    select(EventType)
                    .where(EventType.host_id == host.id, EventType.status.in_(("active", "hidden")))
                    .order_by(EventType.created_at)
                )
            ).all()
            for extra in types[limit:]:
                extra.status = "hidden"
                extra.version += 1
        limit = plans.limit_of(ent, "calendars")
        if limit >= 0:
            external = (
                await session.scalars(
                    select(CalendarLink)
                    .where(
                        CalendarLink.host_id == host.id,
                        CalendarLink.provider != "internal",
                        CalendarLink.status != "revoked",
                    )
                    .order_by(CalendarLink.created_at)
                )
            ).all()
            for extra_link in external[limit:]:
                extra_link.check_conflicts = False
    if not plans.allows_flag(ent, "round_robin"):
        for pool in (await session.scalars(select(Pool).where(Pool.tenant_id == org_id))).all():
            pool.status = "readonly"


async def on_message_failed(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """Core could not deliver a message: try the guest's next channel (spec §3 "کانال و جایگزین")."""
    message_id = event["data"].get("message_id") or event["data"].get("id")
    if not message_id:
        return
    row = await session.scalar(select(Reminder).where(Reminder.comms_notification_id == message_id))
    if row is None or row.audience != "guest":
        return
    await bind_tenant(session, row.tenant_id)
    guest = await session.scalar(select(Guest).where(Guest.booking_id == row.booking_id))
    # the only channel after an SMS is e-mail; without an address there is nothing to try again
    nxt = "email" if row.channel != "email" and guest is not None and guest.email_enc else None
    if nxt is None:
        row.status, row.error = "failed", f"{row.channel}:failed"
        return
    row.status, row.channel, row.send_at, row.attempts = (
        "scheduled",
        nxt,
        clock.now(),
        0,
    )
    row.error = f"{message_id}:failed"


async def on_consent_revoked(
    session: AsyncSession, platform: Platform, event: dict[str, Any]
) -> None:
    """Vaght shares no booking data with another product on a grant of its own: nothing to stop."""
    log.info("consent_revoked", grant_id=event["data"].get("grant_id"))


HANDLERS: dict[str, Handler] = {
    "core.connection.revoked": on_connection_revoked,
    "core.connection.failed": on_sync_failed,
    "core.org.closed": on_org_inactive,
    "core.product.uninstalled": on_org_inactive,
    "core.product.installed": on_product_installed,
    "core.approval.decided": on_approval_decided,
    "core.calendar.changed": on_calendar_changed,
    "core.member.removed": on_member_removed,
    "core.user.deleted": on_user_deleted,
    "core.dsr.requested": on_dsr_requested,
    "core.entitlement.changed": on_entitlement_changed,
    "core.message.failed": on_message_failed,
    "core.consent.revoked": on_consent_revoked,
}
