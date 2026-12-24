import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.crypto import contact_hash
from resana_core.errors import ProblemError, conflict, invalid, not_found
from resana_core.i18n import Translator
from resana_core.kit.ids import new_id
from resana_core.kit.text import normalize_email, normalize_phone
from resana_core.models import DsrRequest, Grant, Product, User
from resana_core.runtime import Runtime
from resana_core.services import comms, files, orgs
from resana_core.templating import EmailContent


async def create_grant(
    session: AsyncSession,
    *,
    org_id: str,
    product: str,
    purpose: str,
    resource: str | None,
    user_id: str | None = None,
    contact: str | None = None,
    subject_ref: str | None = None,
    scope: list[str] | None = None,
) -> Grant:
    if not user_id and not contact:
        raise invalid("a grant needs a user or a verified contact")
    grant = Grant(
        id=new_id("grt"),
        subject_type="user" if user_id else "contact",
        user_id=user_id,
        contact_hash=contact_hash(contact) if contact else None,
        subject_ref=subject_ref,
        org_id=org_id,
        product=product,
        purpose=purpose,
        resource=resource,
        scope=scope or [],
        created_at=datetime.now(UTC),
    )
    session.add(grant)
    await session.flush()
    await outbox.emit(
        session,
        "core.consent.granted",
        key=grant.id,
        org_id=org_id,
        data={
            "grant_id": grant.id,
            "org_id": org_id,
            "purpose": purpose,
            "product": product,
            "resource": resource,
            "subject": f"user:{user_id}" if user_id else subject_ref,
        },
    )
    return grant


async def check(session: AsyncSession, grant_id: str) -> Grant | None:
    grant = await session.get(Grant, grant_id)
    if grant is None or grant.revoked_at is not None:
        return None
    return grant


async def revoke(session: AsyncSession, grant: Grant) -> None:
    if grant.revoked_at is not None:
        return
    grant.revoked_at = datetime.now(UTC)
    await outbox.emit(
        session,
        "core.consent.revoked",
        key=grant.id,
        org_id=grant.org_id,
        data={
            "grant_id": grant.id,
            "purpose": grant.purpose,
            "product": grant.product,
            "resource": grant.resource,
        },
    )


def _subject(user: User | None, email: str | None, phone: str | None) -> tuple[dict[str, Any], str]:
    emails = sorted(
        {
            e
            for e in (normalize_email(user.email) if user else None, normalize_email(email or ""))
            if e
        }
    )
    phones = sorted(
        {
            p
            for p in (
                normalize_phone(user.phone or "") if user and user.phone else None,
                normalize_phone(phone or ""),
            )
            if p
        }
    )
    if not emails and not phones:
        raise invalid("a verified email or mobile number is required")
    key = emails[0] if emails else phones[0]
    subject: dict[str, Any] = {"emails": emails, "phones": phones}
    if user:
        subject["user_id"] = user.id
    return subject, contact_hash(key)


async def request_dsr(
    session: AsyncSession,
    rt: Runtime,
    *,
    kind: str,
    user: User | None,
    email: str | None = None,
    phone: str | None = None,
) -> DsrRequest:
    """Open a data-subject request. An export (and a deletion for someone without an account)
    fans out to products at once; an account deletion is ``scheduled``: it waits
    ``CORE_DSR_ERASE_AFTER_HOURS``, cancellable, and the scheduler erases the account and tells
    products when the window ends (services.erasure)."""
    if kind not in ("access", "delete"):
        raise invalid("kind must be access or delete", field="kind")
    if user is not None and user.erased_at is not None:
        raise not_found("account")
    subject, digest = _subject(user, email, phone)
    if kind == "delete" and user is not None:
        return await _schedule_erasure(session, rt, user, digest, subject)
    products = await dsr_products(session)
    request = DsrRequest(
        id=new_id("dsrr"),
        kind=kind,
        user_id=user.id if user else None,
        contact_hash=digest,
        subject=subject,
        status="open",
        expected_products=products,
        results={},
        created_at=datetime.now(UTC),
    )
    session.add(request)
    await session.flush()
    await announce(session, request)
    return request


async def dsr_products(session: AsyncSession) -> list[str]:
    return [
        p.id for p in (await session.scalars(select(Product).where(Product.dsr.is_(True)))).all()
    ]


async def announce(session: AsyncSession, request: DsrRequest) -> None:
    """``core.dsr.requested``: every product in ``expected_products`` answers on
    ``/dsr/{id}/result``."""
    await outbox.emit(
        session,
        "core.dsr.requested",
        key=request.id,
        data={
            "dsr_id": request.id,
            "kind": request.kind,
            "subject": request.subject,
            "products": request.expected_products,
        },
    )


def sole_owner_problem(blocking: list[Any]) -> ProblemError:
    names = ", ".join(org.name for org in blocking)
    return ProblemError(
        409,
        "sole_owner",
        f"you are the only owner of {names}: make another member an owner or close the "
        "organization first",
        orgs=[{"id": org.id, "name": org.name} for org in blocking],
    )


async def _schedule_erasure(
    session: AsyncSession, rt: Runtime, user: User, digest: str, subject: dict[str, Any]
) -> DsrRequest:
    blocking = await orgs.sole_owned_orgs(session, user.id)
    if blocking:
        raise sole_owner_problem(blocking)
    pending = await session.scalar(
        select(DsrRequest).where(
            DsrRequest.user_id == user.id,
            DsrRequest.kind == "delete",
            DsrRequest.status == "scheduled",
        )
    )
    if pending is not None:
        return pending
    now = datetime.now(UTC)
    erase_after = now + timedelta(hours=rt.settings.dsr_erase_after_hours)
    request = DsrRequest(
        id=new_id("dsrr"),
        kind="delete",
        user_id=user.id,
        contact_hash=digest,
        subject=subject,
        status="scheduled",
        expected_products=[],
        results={},
        created_at=now,
        erase_after=erase_after,
    )
    session.add(request)
    await session.flush()
    await audit.record(
        session,
        org_id=None,
        product="core",
        actor={"type": "user", "id": user.id},
        action="dsr.scheduled",
        subject=user.id,
        meta={"dsr_id": request.id, "erase_after": erase_after.isoformat()},
    )
    t = Translator(user.locale)
    await comms.send_platform_email(
        session,
        rt,
        to=user.email,
        locale=t.locale,
        content=EmailContent(
            subject=t("email.dsr.scheduled.subject"),
            heading=t("email.dsr.scheduled.heading"),
            paragraphs=[
                t(
                    "email.dsr.scheduled.body",
                    when=t.datetime(erase_after, user.timezone),
                )
            ],
            button=(t("email.dsr.scheduled.button"), f"{rt.settings.public_url}/account/privacy"),
        ),
    )
    return request


async def cancel_dsr(session: AsyncSession, *, user: User, dsr_id: str) -> DsrRequest:
    """The person changes their mind before the grace window ends."""
    request = await session.get(DsrRequest, dsr_id, with_for_update=True)
    if request is None or request.user_id != user.id:
        raise not_found("data request")
    if request.kind != "delete" or request.status != "scheduled":
        raise conflict("only a deletion that is still waiting can be cancelled")
    request.status = "cancelled"
    request.cancelled_at = datetime.now(UTC)
    await audit.record(
        session,
        org_id=None,
        product="core",
        actor={"type": "user", "id": user.id},
        action="dsr.cancelled",
        subject=user.id,
        meta={"dsr_id": request.id},
    )
    return request


async def record_result(
    session: AsyncSession,
    rt: Runtime,
    *,
    dsr_id: str,
    product: str,
    status: str,
    summary: dict[str, Any],
) -> DsrRequest:
    request = await session.get(DsrRequest, dsr_id, with_for_update=True)
    if request is None or product not in request.expected_products:
        # only a product the request was sent to answers it
        raise not_found("data request")
    results = dict(request.results)
    results[product] = {"status": status, "summary": summary, "at": datetime.now(UTC).isoformat()}
    request.results = results
    if set(request.expected_products) <= set(results) and request.status == "open":
        await complete(session, rt, request)
    return request


async def complete(session: AsyncSession, rt: Runtime, request: DsrRequest) -> None:
    request.status = "completed"
    request.completed_at = datetime.now(UTC)
    user = await session.get(User, request.user_id) if request.user_id else None
    live = user if user is not None and user.erased_at is None else None
    if request.kind == "access":
        if user is not None and live is None:
            # the account was erased while products were answering: nothing of it is exported
            request.status = "cancelled"
            request.note = "account erased"
            return
        export = {
            "request_id": request.id,
            "generated_at": request.completed_at.isoformat(),
            "account": {
                "id": live.id,
                "name": live.name,
                "email": live.email,
                "phone": live.phone,
                "locale": live.locale,
                "created_at": live.created_at.isoformat() if live.created_at else None,
            }
            if live
            else None,
            "products": request.results,
        }
        stored = await files.store_bytes(
            session,
            rt,
            org_id=None,
            product="core",
            name=f"data-export-{request.id}.json",
            content_type="application/json",
            data=json.dumps(export, ensure_ascii=False, indent=2).encode(),
            owner_user_id=request.user_id,
            retain_days=30,
        )
        request.export_file_id = stored.id
    to = live.email if live else (request.subject.get("emails") or [None])[0]
    if to:
        t = Translator(user.locale if user else "en")
        await comms.send_platform_email(
            session,
            rt,
            to=to,
            locale=t.locale,
            content=EmailContent(
                subject=t(f"email.dsr.{request.kind}.subject"),
                heading=t(f"email.dsr.{request.kind}.heading"),
                paragraphs=[t(f"email.dsr.{request.kind}.body")],
                button=(t("email.dsr.button"), f"{rt.settings.public_url}/account/privacy")
                if live
                else None,
            ),
            retain_recipient=request.kind == "access",
        )
    if request.kind == "delete":
        # the address was kept only to say the erasure is done; the request keeps who, not how
        # to reach them
        request.subject = {k: v for k, v in request.subject.items() if k == "user_id"}
