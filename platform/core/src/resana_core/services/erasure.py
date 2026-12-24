"""Account erasure: what happens when a deletion request's grace window ends.

One transaction per account. The user row stays, tombstoned (no name, e-mail, phone or
password; ``erased_at`` set), so foreign keys, the audit chain and products' records keep a valid
id that can never sign in or be found again. Everything else Core keeps about the person is
deleted, revoked or anonymised, their own files' bytes are removed from object storage before
the transaction commits (a failed commit is retried on the next run; deleting a missing object is
a no-op), and ``core.user.deleted`` goes out through the outbox so every product erases its own
copies. Agent runs and approvals still open for the person are cancelled
(:func:`resana_core.agents.service.end_for_erased_person`), so nothing an agent was doing for them
can start again. Running it again for the same request changes nothing.
"""

from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.agents import service as agents
from resana_core.crypto import contact_hash
from resana_core.i18n import Translator
from resana_core.kit.text import normalize_email
from resana_core.models import (
    AuthCode,
    AutonomyProfile,
    Availability,
    BrowserSession,
    CalendarEvent,
    Connection,
    DsrRequest,
    FederatedIdentity,
    Grant,
    Handoff,
    HireRecord,
    Invitation,
    MarketApplication,
    Membership,
    MemoryItem,
    Message,
    NetworkProfile,
    Notification,
    NotificationPreference,
    OAuthConsent,
    OneTimeCode,
    RefreshToken,
    Relation,
    StoredFile,
    User,
)
from resana_core.runtime import Runtime
from resana_core.services import comms, consent, network, orgs
from resana_core.templating import EmailContent

log = structlog.get_logger(__name__)

TOMBSTONE_DOMAIN = "erased.invalid"  # RFC 2606: can never be a real mailbox


class ErasureError(RuntimeError):
    pass


def tombstone_email(user_id: str) -> str:
    return f"{user_id}@{TOMBSTONE_DOMAIN}"


async def erase_due(rt: Runtime, *, now: datetime | None = None, limit: int = 50) -> int:
    """The scheduler job: erase every account whose deletion request's window has ended.
    Each account is its own transaction; replicas skip requests another one holds, and one that
    fails (object storage down) is retried on the next run without holding up the others."""
    moment = now or datetime.now(UTC)
    erased = 0
    failed: list[str] = []
    for _ in range(limit):
        current = ""
        try:
            async with rt.sessionmaker() as session, session.begin():
                request = await session.scalar(
                    select(DsrRequest)
                    .where(
                        DsrRequest.status == "scheduled",
                        DsrRequest.kind == "delete",
                        DsrRequest.erase_after <= moment,
                        DsrRequest.id.not_in(failed),
                    )
                    .order_by(DsrRequest.erase_after)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if request is None:
                    break
                current = request.id
                if await erase(session, rt, request, now=moment):
                    erased += 1
        except Exception:
            if not current:
                raise  # the database itself failed: the scheduler logs it and runs again later
            log.exception("core.erasure_failed", dsr_id=current)
            failed.append(current)
    if erased:
        log.info("core.erasure", erased=erased)
    if failed:
        # the others went through; failing the run counts it in core_scheduler_job_runs_total
        raise ErasureError(f"{len(failed)} erasures failed and will be retried: {failed}")
    return erased


async def erase(
    session: AsyncSession, rt: Runtime, request: DsrRequest, *, now: datetime | None = None
) -> bool:
    """Erase the account behind a scheduled deletion request; False when it was blocked."""
    moment = now or datetime.now(UTC)
    user = (
        await session.get(User, request.user_id, with_for_update=True) if request.user_id else None
    )
    if user is None or user.erased_at is not None:
        request.status = "completed"
        request.completed_at = request.completed_at or moment
        return False
    blocking = await orgs.sole_owned_orgs(session, user.id)
    if blocking:
        await _block(session, rt, request, user, blocking)
        return False

    emails = sorted(
        {e for e in (normalize_email(user.email), *request.subject.get("emails", [])) if e}
    )
    phones = sorted({p for p in (user.phone, *request.subject.get("phones", [])) if p})
    hashes = [contact_hash(value) for value in (*emails, *phones)]
    org_ids = list(
        (
            await session.scalars(
                select(Membership.org_id)
                .where(Membership.user_id == user.id)
                .order_by(Membership.org_id)
            )
        ).all()
    )
    counts: dict[str, int] = {}

    counts["files"] = await _erase_files(session, rt, user)
    counts.update(await _revoke_access(session, user, hashes))
    counts["orgs"] = await _leave_orgs(session, user, org_ids, emails, moment)
    counts.update(await _erase_personal_rows(session, user, moment))
    counts.update(await agents.end_for_erased_person(session, rt.settings, user.id))
    counts["messages"] = await _anonymise_messages(session, hashes)
    await _close_other_requests(session, request, user)

    user.name = ""
    user.email = tombstone_email(user.id)
    user.email_verified_at = None
    user.phone = None
    user.phone_verified_at = None
    user.password_hash = None
    user.profile = {}
    user.default_resume_file_id = None
    user.is_staff = False
    user.last_login_at = None
    user.failed_logins = 0
    user.locked_until = None
    user.disabled_at = user.disabled_at or moment
    user.erased_at = moment

    request.expected_products = await consent.dsr_products(session)
    request.status = "open"
    request.note = None
    await outbox.emit(
        session,
        "core.user.deleted",
        key=user.id,
        data={
            "user_id": user.id,
            "org_ids": org_ids,
            "requested_at": request.created_at.isoformat(),
            "erased_at": moment.isoformat(),
        },
    )
    await consent.announce(session, request)
    await audit.record(
        session,
        org_id=None,
        product="core",
        actor={"type": "system", "id": "erasure"},
        action="user.erased",
        subject=user.id,
        meta={"dsr_id": request.id, **counts},
    )
    if not request.expected_products:
        await consent.complete(session, rt, request)
    await session.flush()
    return True


async def _block(
    session: AsyncSession, rt: Runtime, request: DsrRequest, user: User, blocking: list[Any]
) -> None:
    """The person became an org's only owner during the window: nothing is erased, and they are
    told what to do before asking again."""
    problem = consent.sole_owner_problem(blocking)
    request.status = "blocked"
    request.note = problem.detail
    await audit.record(
        session,
        org_id=None,
        product="core",
        actor={"type": "system", "id": "erasure"},
        action="dsr.blocked",
        subject=user.id,
        meta={"dsr_id": request.id, "orgs": [org.id for org in blocking]},
    )
    t = Translator(user.locale)
    await comms.send_platform_email(
        session,
        rt,
        to=user.email,
        locale=t.locale,
        content=EmailContent(
            subject=t("email.dsr.blocked.subject"),
            heading=t("email.dsr.blocked.heading"),
            paragraphs=[t("email.dsr.blocked.body", orgs=", ".join(o.name for o in blocking))],
            button=(t("email.dsr.button"), f"{rt.settings.public_url}/account/privacy"),
        ),
    )


async def _erase_files(session: AsyncSession, rt: Runtime, user: User) -> int:
    """The person's own files (no org: résumés, exports, uploads) and those they shared through
    applications and hand-offs go, bytes first. Files they uploaded for an org are the org's and
    stay, no longer tied to them."""
    shared = select(MarketApplication.file_id).where(
        MarketApplication.user_id == user.id, MarketApplication.file_id.is_not(None)
    )
    handed = select(Handoff.file_id).where(Handoff.user_id == user.id)
    rows = (
        await session.scalars(
            select(StoredFile).where(
                or_(
                    (StoredFile.owner_user_id == user.id) & StoredFile.org_id.is_(None),
                    StoredFile.id.in_(shared),
                    StoredFile.id.in_(handed),
                    StoredFile.id == user.default_resume_file_id,
                )
            )
        )
    ).all()
    for stored in rows:
        # raises on a storage failure: the transaction rolls back and the next run retries
        await rt.storage.delete(stored.storage_key)
    if rows:
        await session.execute(delete(StoredFile).where(StoredFile.id.in_([r.id for r in rows])))
    await session.execute(
        update(StoredFile).where(StoredFile.owner_user_id == user.id).values(owner_user_id=None)
    )
    return len(rows)


async def _revoke_access(session: AsyncSession, user: User, hashes: list[str]) -> dict[str, int]:
    """Every way to act as the person ends: sessions, refresh tokens, codes, app consents and
    linked sign-ins are deleted (access tokens already issued stop working because the account
    is disabled: /userinfo, /platform/v1 and introspection all check it)."""
    out: dict[str, int] = {}
    for name, statement in (
        ("sessions", delete(BrowserSession).where(BrowserSession.user_id == user.id)),
        ("refresh_tokens", delete(RefreshToken).where(RefreshToken.user_id == user.id)),
        ("auth_codes", delete(AuthCode).where(AuthCode.user_id == user.id)),
        ("app_consents", delete(OAuthConsent).where(OAuthConsent.user_id == user.id)),
        ("linked_sign_ins", delete(FederatedIdentity).where(FederatedIdentity.user_id == user.id)),
        (
            "codes",
            delete(OneTimeCode).where(
                or_(OneTimeCode.user_id == user.id, OneTimeCode.destination_hash.in_(hashes))
            ),
        ),
    ):
        result = await session.execute(statement)
        out[name] = int(getattr(result, "rowcount", 0) or 0)
    grants = (
        await session.scalars(
            select(Grant).where(Grant.user_id == user.id, Grant.revoked_at.is_(None))
        )
    ).all()
    for grant in grants:
        await consent.revoke(session, grant)
    out["grants"] = len(grants)
    return out


async def _leave_orgs(
    session: AsyncSession, user: User, org_ids: list[str], emails: list[str], moment: datetime
) -> int:
    for org_id in org_ids:
        await outbox.emit(
            session,
            "core.member.removed",
            key=f"{org_id}:{user.id}",
            org_id=org_id,
            data={"org_id": org_id, "user_id": user.id, "reason": "erased"},
        )
        await audit.record(
            session,
            org_id=org_id,
            product="core",
            actor={"type": "system", "id": "erasure"},
            action="member.removed",
            subject=user.id,
            meta={"reason": "erased"},
        )
    await session.execute(delete(Membership).where(Membership.user_id == user.id))
    await session.execute(delete(Relation).where(Relation.subject == user.id))
    # invitations name the person by address: open ones are withdrawn, every one forgets it
    invited = func.lower(Invitation.email).in_(emails) | (Invitation.accepted_by == user.id)
    await session.execute(
        update(Invitation)
        .where(invited, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    await session.execute(
        update(Invitation).where(invited).values(email=tombstone_email(user.id), name=None)
    )
    return len(org_ids)


async def _erase_personal_rows(
    session: AsyncSession, user: User, moment: datetime
) -> dict[str, int]:
    out: dict[str, int] = {}
    profile = await session.scalar(select(NetworkProfile).where(NetworkProfile.user_id == user.id))
    if profile is not None:
        await network.delete_profile(session, profile)
    out["network_profile"] = int(profile is not None)
    for name, statement in (
        ("availability", delete(Availability).where(Availability.user_id == user.id)),
        (
            "notification_preferences",
            delete(NotificationPreference).where(NotificationPreference.user_id == user.id),
        ),
        ("notifications", delete(Notification).where(Notification.user_id == user.id)),
        ("applications", delete(MarketApplication).where(MarketApplication.user_id == user.id)),
        ("handoffs", delete(Handoff).where(Handoff.user_id == user.id)),
        ("hire_records", delete(HireRecord).where(HireRecord.user_id == user.id)),
        ("agent_memory", delete(MemoryItem).where(MemoryItem.user_id == user.id)),
        ("autonomy_profiles", delete(AutonomyProfile).where(AutonomyProfile.user_id == user.id)),
        ("connections", delete(Connection).where(Connection.user_id == user.id)),
    ):
        result = await session.execute(statement)
        out[name] = int(getattr(result, "rowcount", 0) or 0)
    # an org's calendar keeps its events; the person is no longer on them
    await session.execute(
        update(CalendarEvent)
        .where(CalendarEvent.organizer_user_id == user.id)
        .values(organizer_user_id=None)
    )
    events = (
        await session.scalars(
            select(CalendarEvent).where(CalendarEvent.attendee_user_ids.contains([user.id]))
        )
    ).all()
    for event in events:
        event.attendee_user_ids = [u for u in event.attendee_user_ids if u != user.id]
    out["calendar_events"] = len(events)
    return out


async def _anonymise_messages(session: AsyncSession, hashes: list[str]) -> int:
    """Messages sent to the person keep their delivery record (counts, billing) but lose the
    address and the words; anything still waiting is not sent."""
    if not hashes:
        return 0
    await session.execute(
        update(Message)
        .where(
            Message.recipient_hash.in_(hashes),
            Message.status.in_(("queued", "retrying", "standby")),
        )
        .values(status="suppressed", error="recipient erased", next_attempt_at=None)
    )
    result = await session.execute(
        update(Message)
        .where(Message.recipient_hash.in_(hashes))
        .values(
            recipient=None,
            recipient_name=None,
            subject=None,
            body="",
            html=None,
            attachments=[],
            headers={},
            buttons=[],
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def _close_other_requests(session: AsyncSession, request: DsrRequest, user: User) -> None:
    """Earlier requests keep who asked and what happened, not the addresses; an export still
    being assembled is dropped (its file went with the person's files)."""
    others = (DsrRequest.user_id == user.id) & (DsrRequest.id != request.id)
    await session.execute(
        update(DsrRequest)
        .where(others, DsrRequest.status.in_(("open", "scheduled", "blocked")))
        .values(status="cancelled", note="account erased")
    )
    await session.execute(
        update(DsrRequest)
        .where(others)
        .values(subject=func.jsonb_build_object("user_id", user.id), export_file_id=None)
    )
