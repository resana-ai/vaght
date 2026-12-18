"""Guest data, retention and data-subject requests (spec §5 "نگه‌داری و حذف داده", §10).

A guest's name, contact and form answers live until the retention period ends (12 months after the
meeting by default, 3 to 24 by choice) and are then removed; the booking stays for the host's
statistics as "deleted guest". The same happens at once when the guest asks (from the manage link
or a DSR). Busy intervals never held personal data; a revoked connection drops its cache entirely.
"""

import json
from datetime import timedelta
from typing import Any

import structlog
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.db import rows_affected
from vaght_api.domain.statuses import ACTIVE
from vaght_api.models.booking import (
    Booking,
    EventType,
    Guest,
    HostBlock,
    LinkPreference,
    Reminder,
    SchedulingLink,
)
from vaght_api.models.hosting import Host, HostSettings, OrgSettings
from vaght_api.models.ops import AbuseReport, Operation
from vaght_api.platform import Platform
from vaght_api.platform.http import valid_identifier
from vaght_api.services.common import bind_tenant, phone_key, unseal
from vaght_common.phone import normalize_phone

log = structlog.get_logger()
REMINDER_LOG_DAYS = 90
LINK_DATA_DAYS = 90
ABUSE_DAYS = 365
DEFAULT_MONTHS = 12


async def anonymise_guest(session: AsyncSession, guest: Guest, *, reason: str) -> None:
    """Remove name, contact, answers and the manage link; the booking itself stays."""
    now = clock.now()
    guest.name = None
    guest.phone_enc = guest.email_enc = guest.answers_enc = guest.manage_token_enc = None
    guest.phone_key = None
    guest.resana_user_id = None
    guest.channels = []
    guest.manage_token_hash = f"~deleted:{guest.id}"[:64]
    guest.anonymised_at = now
    await session.execute(
        update(Reminder)
        .where(
            Reminder.booking_id == guest.booking_id,
            Reminder.audience == "guest",
            Reminder.status == "scheduled",
        )
        .values(status="skipped", error="guest data deleted")
    )
    log.info("guest_anonymised", guest_id=guest.id, reason=reason)


async def retention_run(session: AsyncSession, now: Any = None) -> dict[str, int]:
    """The daily retention job: guests, link data, reminder logs, abuse reports, operations."""
    now = now or clock.now()
    counts = {"guests": 0, "links": 0, "reminders": 0, "reports": 0, "operations": 0}
    rows = (
        await session.execute(
            select(Guest, Booking, EventType.host_id)
            .join(Booking, Booking.id == Guest.booking_id)
            .join(EventType, EventType.id == Booking.event_type_id)
            .where(Guest.anonymised_at.is_(None), Booking.end_at < now - timedelta(days=90))
        )
    ).all()
    months_cache: dict[str, int] = {}
    for guest, booking, host_id in rows:
        key = host_id or booking.tenant_id
        if key not in months_cache:
            hs = await session.get(HostSettings, host_id) if host_id else None
            org = await session.get(OrgSettings, booking.tenant_id)
            months_cache[key] = (
                (hs.guest_retention_months if hs else None)
                or (org.guest_retention_months if org else None)
                or DEFAULT_MONTHS
            )
        if booking.end_at < now - timedelta(days=30 * months_cache[key]):
            await anonymise_guest(session, guest, reason="retention")
            counts["guests"] += 1
    old_links = (
        await session.scalars(
            select(SchedulingLink).where(
                SchedulingLink.status != "active",
                SchedulingLink.expires_at < now - timedelta(days=LINK_DATA_DAYS),
                SchedulingLink.prefill_enc.is_not(None),
            )
        )
    ).all()
    for link in old_links:
        link.prefill_enc = None
        link.token_enc = None
        await session.execute(
            delete(LinkPreference).where(LinkPreference.scheduling_link_id == link.id)
        )
        counts["links"] += 1
    result = await session.execute(
        delete(Reminder).where(
            Reminder.status != "scheduled",
            Reminder.created_at < now - timedelta(days=REMINDER_LOG_DAYS),
        )
    )
    counts["reminders"] = rows_affected(result)
    reports = await session.execute(
        update(AbuseReport)
        .where(
            AbuseReport.created_at < now - timedelta(days=ABUSE_DAYS),
            AbuseReport.reporter_hash.is_not(None),
        )
        .values(reporter_hash=None)
    )
    counts["reports"] = rows_affected(reports)
    ops = await session.execute(delete(Operation).where(Operation.expires_at < now))
    counts["operations"] = rows_affected(ops)
    return counts


async def _every_tenant(session: AsyncSession) -> None:
    """Back to the system view after rows of one organisation were bound: one person's data can be
    in several."""
    await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))


async def _guests_of(
    session: AsyncSession, user_id: str | None, emails: list[str], phones: list[str]
) -> list[Guest]:
    """The person's guest rows in every organisation: by account, by the tenant's phone key, and
    by e-mail, which has no key, so the encrypted value is compared (a data request is rare)."""
    found: set[str] = set()
    if user_id:
        found |= set(
            (await session.scalars(select(Guest.id).where(Guest.resana_user_id == user_id))).all()
        )
    numbers = [n for n in (normalize_phone(p) for p in phones if p) if n]
    if numbers:
        tenants = (
            await session.scalars(
                select(Guest.tenant_id).where(Guest.phone_key.is_not(None)).distinct()
            )
        ).all()
        for tenant in tenants:
            keys = [phone_key(tenant, n) for n in numbers]
            found |= set(
                (
                    await session.scalars(
                        select(Guest.id).where(Guest.tenant_id == tenant, Guest.phone_key.in_(keys))
                    )
                ).all()
            )
    wanted = {e.strip().lower() for e in emails if e}
    if wanted:
        rows = await session.stream(
            select(Guest.id, Guest.tenant_id, Guest.email_enc)
            .where(Guest.email_enc.is_not(None))
            .execution_options(yield_per=500)
        )
        async for guest_id, tenant, sealed in rows:
            if (unseal(tenant, sealed) or "").strip().lower() in wanted:
                found.add(guest_id)
    if not found:
        return []
    return list(
        (
            await session.scalars(
                select(Guest).where(Guest.id.in_(found)).order_by(Guest.created_at)
            )
        ).all()
    )


async def _host_export(session: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    """The person's own booking pages. Their guests' names and contacts are other people's data
    and are left out."""
    out: list[dict[str, Any]] = []
    await _every_tenant(session)
    for host in (await session.scalars(select(Host).where(Host.user_id == user_id))).all():
        await bind_tenant(session, host.tenant_id)
        types = (await session.scalars(select(EventType).where(EventType.host_id == host.id))).all()
        held = (
            await session.scalars(
                select(Booking)
                .where(Booking.host_ids.contains([host.id]))
                .order_by(Booking.start_at)
            )
        ).all()
        out.append(
            {
                "organisation": host.tenant_id,
                "username": host.username,
                "name": host.display_name,
                "headline": host.headline,
                "email": host.email,
                "phone": host.phone,
                "status": host.status,
                "event_types": [
                    {"id": t.id, "slug": t.slug, "title": t.title, "status": t.status}
                    for t in types
                ],
                "bookings": [
                    {"id": b.id, "start": b.start_at.isoformat(), "status": b.status} for b in held
                ],
            }
        )
    return out


async def erase_person(
    session: AsyncSession, user_id: str | None, emails: list[str], phones: list[str]
) -> None:
    for g in await _guests_of(session, user_id, emails, phones):
        await bind_tenant(session, g.tenant_id)
        await anonymise_guest(session, g, reason="dsr")
        await session.flush()
    if user_id:
        await _every_tenant(session)
        await erase_host_data(session, user_id)


async def handle_dsr(session: AsyncSession, platform: Platform, data: dict[str, Any]) -> str:
    """Core's ``core.dsr.requested``: export (``access``) or erase (``delete``) what Vaght holds
    about one person, as a guest and as a host, and report back. Core waits for every product it
    asked, so a person Vaght does not know is answered too; an unknown kind is never guessed."""
    dsr_id = data.get("dsr_id")
    products = data.get("products", ["vaght"])
    if not valid_identifier(dsr_id) or not isinstance(products, list) or "vaght" not in products:
        return "ignored"
    subject = data.get("subject") or {}
    user_id = subject.get("user_id")
    emails, phones = list(subject.get("emails") or []), list(subject.get("phones") or [])
    kind = data.get("kind")
    if kind in {"delete", "erase"}:
        await erase_person(session, user_id, emails, phones)
        await platform.report_dsr_result(dsr_id=str(dsr_id), status="completed")
        return "erased"
    if kind not in {"access", "export"}:
        log.error("dsr_kind_unknown", dsr_id=dsr_id, kind=kind)
        await platform.report_dsr_result(dsr_id=str(dsr_id), status="failed")
        return "failed"
    items: list[dict[str, Any]] = []
    for g in await _guests_of(session, user_id, emails, phones):
        await bind_tenant(session, g.tenant_id)
        b = await session.get(Booking, g.booking_id)
        items.append(
            {
                "booking_id": g.booking_id,
                "name": g.name,
                "phone": unseal(g.tenant_id, g.phone_enc),
                "email": unseal(g.tenant_id, g.email_enc),
                "answers": json.loads(unseal(g.tenant_id, g.answers_enc) or "{}"),
                "start": b.start_at.isoformat() if b else None,
                "status": b.status if b else None,
            }
        )
    package = {
        "product": "vaght",
        "bookings_as_guest": items,
        "booking_pages": await _host_export(session, user_id) if user_id else [],
    }
    export_id = await platform.store_file(
        filename=f"vaght-dsr-{dsr_id}.json",
        content_type="application/json",
        data=json.dumps(package, ensure_ascii=False).encode(),
        purpose="dsr_export",
        org_id=None,
    )
    await platform.report_dsr_result(
        dsr_id=str(dsr_id), status="completed", export_file_id=export_id
    )
    return "exported"


async def erase_host_data(session: AsyncSession, user_id: str) -> int:
    """Delete a host account: future bookings are cancelled (their guests are told), the page and
    its settings are removed. The address stays locked for 180 days."""
    from vaght_api.models.hosting import UsernameHistory
    from vaght_api.services import bookings

    hosts = (await session.scalars(select(Host).where(Host.user_id == user_id))).all()
    for host in hosts:
        await bind_tenant(session, host.tenant_id)
        upcoming = (
            await session.scalars(
                select(Booking).where(
                    Booking.host_ids.contains([host.id]),
                    Booking.status.in_(tuple(ACTIVE)),
                    Booking.start_at > clock.now(),
                )
            )
        ).all()
        for b in upcoming:
            await bookings.cancel(
                session, None, b, by="system", reason_code="other", ignore_cutoff=True
            )
        session.add(
            UsernameHistory(
                id=f"unh_{host.id[4:]}",
                tenant_id=host.tenant_id,
                old_username=host.username,
                host_id=None,
                changed_at=clock.now(),
                redirect_until=clock.now(),
                locked_until=clock.now() + timedelta(days=180),
            )
        )
        await session.execute(
            update(HostBlock).where(HostBlock.host_id == host.id).values(active=False)
        )
        await session.delete(host)
    return len(hosts)
