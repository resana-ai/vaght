import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.crypto import random_token, token_hash
from resana_core.errors import ProblemError, conflict, forbidden, invalid, not_found
from resana_core.i18n import Translator
from resana_core.kit.ids import new_id
from resana_core.kit.text import to_ascii_digits, transliterate
from resana_core.models import (
    Invitation,
    Membership,
    Org,
    Plan,
    Product,
    Relation,
    Subscription,
    User,
    VerificationRequest,
)
from resana_core.runtime import Runtime
from resana_core.services import accounts, billing, comms, installs, marketplace
from resana_core.templating import EmailContent

ROLES = ("owner", "admin", "recruiter", "hiring_manager", "interviewer", "viewer", "employee")
MANAGERS = ("owner", "admin")
SCOPED_ROLES = ("hiring_manager", "interviewer", "viewer")
INVITATION_DAYS = 14
_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(value: str) -> str:
    latin = transliterate(value) if re.search(r"[؀-ۿ]", value) else value
    slug = _SLUG.sub("-", latin.lower()).strip("-")
    return slug[:40] or "org"


async def unique_slug(session: AsyncSession, base: str) -> str:
    slug = slugify(base)
    candidate = slug
    for index in range(2, 200):
        if await session.scalar(select(Org.id).where(Org.slug == candidate)) is None:
            return candidate
        candidate = f"{slug}-{index}"
    return f"{slug}-{random_token(4).lower()}"


async def role_of(session: AsyncSession, org_id: str, user_id: str) -> str | None:
    return await session.scalar(
        select(Membership.role).where(Membership.org_id == org_id, Membership.user_id == user_id)
    )


async def require_role(
    session: AsyncSession, org_id: str, user_id: str, roles: tuple[str, ...]
) -> str:
    role = await role_of(session, org_id, user_id)
    if role is None:
        raise ProblemError(404, "not_found", "organization not found")
    if role not in roles:
        raise forbidden("only owners and admins can do this")
    return role


async def get_org(session: AsyncSession, org_id: str) -> Org:
    org = await session.get(Org, org_id)
    if org is None or org.deleted_at is not None:
        raise not_found("organization")
    return org


async def create_org(
    session: AsyncSession,
    *,
    user: User,
    name: str,
    name_en: str | None = None,
    website: str | None = None,
    size: str | None = None,
    city: str | None = None,
    industry: str | None = None,
    product: str | None = None,
) -> Org:
    """A new org owned by ``user``. Created through one of a product's clients (``product``), it
    starts with that product installed."""
    cleaned = " ".join(name.split())[:160]
    if len(cleaned) < 2:
        raise invalid("enter your company name", field="name")
    org = Org(
        id=new_id("org"),
        name=cleaned,
        name_en=(name_en or "").strip()[:160] or None,
        slug=await unique_slug(session, name_en or cleaned),
        website=(website or "").strip() or None,
        size=size,
        city=city,
        industry=industry,
        created_by=user.id,
        settings={},
    )
    session.add(org)
    await session.flush()
    session.add(
        Membership(org_id=org.id, user_id=user.id, role="owner", created_at=datetime.now(UTC))
    )
    await billing.ensure_default_subscriptions(session, org.id)
    await outbox.emit(
        session, "core.org.created", key=org.id, org_id=org.id, data={"org_id": org.id}
    )
    await outbox.emit(
        session,
        "core.member.added",
        key=f"{org.id}:{user.id}",
        org_id=org.id,
        data={"org_id": org.id, "user_id": user.id, "role": "owner"},
    )
    await audit.record(
        session,
        org_id=org.id,
        product="core",
        actor={"type": "user", "id": user.id},
        action="org.created",
        subject=org.id,
    )
    if product and await session.get(Product, product) is not None:
        await installs.install(
            session,
            org_id=org.id,
            product=product,
            actor={"type": "user", "id": user.id},
            source="org_created",
        )
    return org


async def update_org(session: AsyncSession, org: Org, actor: User, changes: dict[str, Any]) -> Org:
    allowed = (
        "name",
        "name_en",
        "website",
        "industry",
        "size",
        "city",
        "about_fa",
        "about_en",
        "brand_color",
        "logo_file_id",
    )
    changed = {}
    for key in allowed:
        if key in changes:
            value = changes[key]
            if isinstance(value, str):
                value = value.strip() or None
            if key == "name" and not value:
                raise invalid("enter your company name", field="name")
            if key == "brand_color" and value and not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(value)):
                raise invalid("use a hex color like #8B5CF6", field="brand_color")
            setattr(org, key, value)
            changed[key] = True
    if changed:
        await outbox.emit(
            session,
            "core.company.updated",
            key=org.id,
            org_id=org.id,
            data={"org_id": org.id, "fields": sorted(changed)},
        )
        await audit.record(
            session,
            org_id=org.id,
            product="core",
            actor={"type": "user", "id": actor.id},
            action="org.updated",
            subject=org.id,
            meta={"fields": sorted(changed)},
        )
    return org


async def my_orgs(
    session: AsyncSession, user_id: str, product: str | None = None
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(Org, Membership.role)
            .join(Membership, Membership.org_id == Org.id)
            .where(Membership.user_id == user_id, Org.deleted_at.is_(None))
            .order_by(Org.created_at)
        )
    ).all()
    ids = [org.id for org, _ in rows]
    subscribed = (
        (
            await session.execute(
                select(Subscription, Plan)
                .join(Plan, Plan.id == Subscription.plan_id)
                .where(Subscription.org_id.in_(ids))
                .order_by(Subscription.product)
            )
        ).all()
        if ids
        else []
    )
    plans: dict[str, list[dict[str, str]]] = {}
    for sub, plan in subscribed:
        plans.setdefault(sub.org_id, []).append(
            {
                "product": sub.product,
                "plan": plan.id.removeprefix(f"{sub.product}-"),
                "name_fa": plan.name_fa,
                "name_en": plan.name_en,
            }
        )
    return [
        {
            "id": org.id,
            "name": org.name,
            "name_en": org.name_en,
            "slug": org.slug,
            "role": role,
            "plan": next(
                (p["plan"] for p in plans.get(org.id, []) if p["product"] == product), "free"
            ),
            "plans": plans.get(org.id, []),
            "verified": org.verified_at is not None,
        }
        for org, role in rows
    ]


async def members(
    session: AsyncSession, org_id: str, *, include_invited: bool = True
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.org_id == org_id)
            .order_by(Membership.created_at)
        )
    ).all()
    out: list[dict[str, Any]] = [
        {
            "user_id": user.id,
            "name": user.name,
            "email": user.email,
            "role": membership.role,
            "title": membership.title,
            "avatar_color": accounts.avatar_color(user.id),
            "joined_at": membership.created_at.isoformat(),
            "status": "active" if user.disabled_at is None else "disabled",
        }
        for user, membership in rows
    ]
    if include_invited:
        now = datetime.now(UTC)
        invites = (
            await session.scalars(
                select(Invitation).where(
                    Invitation.org_id == org_id,
                    Invitation.accepted_at.is_(None),
                    Invitation.revoked_at.is_(None),
                    Invitation.expires_at > now,
                )
            )
        ).all()
        out.extend(
            {
                "user_id": None,
                "invitation_id": i.id,
                "name": i.name or i.email,
                "email": i.email,
                "role": i.role,
                "title": None,
                "avatar_color": "#94A3B8",
                "invited_at": i.created_at.isoformat(),
                "expires_at": i.expires_at.isoformat(),
                "status": "invited",
            }
            for i in invites
        )
    return out


async def invite(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    actor: User,
    email: str,
    role: str,
    name: str | None = None,
) -> dict[str, Any]:
    await require_role(session, org_id, actor.id, MANAGERS)
    if role not in ROLES:
        raise invalid("unknown role", field="role")
    if role == "owner" and await role_of(session, org_id, actor.id) != "owner":
        raise forbidden("only owners can invite another owner")
    address = accounts.clean_email(email)
    existing = await accounts.user_by_email(session, address)
    if existing is not None and await role_of(session, org_id, existing.id) is not None:
        raise conflict("this person is already a member", code_hint="already_member")
    seats = await billing.seat_limit(session, org_id)
    if seats is not None:
        used = (
            await session.scalar(
                select(func.count())
                .select_from(Membership)
                .where(Membership.org_id == org_id, Membership.role != "employee")
            )
            or 0
        )
        pending = (
            await session.scalar(
                select(func.count())
                .select_from(Invitation)
                .where(
                    Invitation.org_id == org_id,
                    Invitation.accepted_at.is_(None),
                    Invitation.revoked_at.is_(None),
                    Invitation.expires_at > datetime.now(UTC),
                )
            )
            or 0
        )
        if role != "employee" and used + pending >= seats:
            raise ProblemError(
                402, "plan_limit", "your plan has no free seats", limit="seats", allowed=seats
            )
    now = datetime.now(UTC)
    await session.execute(
        delete(Invitation).where(
            Invitation.org_id == org_id,
            func.lower(Invitation.email) == address,
            Invitation.accepted_at.is_(None),
        )
    )
    token = random_token(32)
    invitation = Invitation(
        id=new_id("inv"),
        org_id=org_id,
        email=address,
        name=(name or "").strip()[:160] or None,
        role=role,
        token_hash=token_hash(token),
        invited_by=actor.id,
        created_at=now,
        expires_at=now + timedelta(days=INVITATION_DAYS),
    )
    session.add(invitation)
    await session.flush()
    org = await get_org(session, org_id)
    locale = existing.locale if existing else actor.locale
    t = Translator(locale)
    brand = rt.settings.brand_name_fa if t.locale == "fa" else rt.settings.brand_name_en
    org_name = org.name_en if t.locale == "en" and org.name_en else org.name
    await comms.send_platform_email(
        session,
        rt,
        to=address,
        name=invitation.name,
        locale=locale,
        org_id=org_id,
        content=EmailContent(
            subject=t("email.invite.subject", inviter=actor.name, org=org_name),
            heading=t("email.invite.heading", org=org_name),
            paragraphs=[
                t(
                    "email.invite.body",
                    inviter=actor.name,
                    org=org_name,
                    role=t(f"roles.{role}"),
                    brand=brand,
                )
            ],
            button=(t("email.invite.button"), f"{rt.settings.public_url}/invitations/{token}"),
            footnote=t("email.invite.footnote", days=INVITATION_DAYS),
            org_name=org_name,
        ),
    )
    await outbox.emit(
        session,
        "core.user.invited",
        key=invitation.id,
        org_id=org_id,
        data={"org_id": org_id, "invitation_id": invitation.id, "role": role},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="member.invited",
        subject=invitation.id,
        meta={"role": role},
    )
    return {
        "user_id": None,
        "invitation_id": invitation.id,
        "name": invitation.name or address,
        "email": address,
        "role": role,
        "avatar_color": "#94A3B8",
        "status": "invited",
        "expires_at": invitation.expires_at.isoformat(),
    }


async def invitation_by_token(session: AsyncSession, token: str) -> Invitation | None:
    row = await session.scalar(select(Invitation).where(Invitation.token_hash == token_hash(token)))
    if (
        row is None
        or row.revoked_at is not None
        or row.accepted_at is not None
        or row.expires_at < datetime.now(UTC)
    ):
        return None
    return row


async def accept_invitation(session: AsyncSession, *, token: str, user: User) -> Org:
    invitation = await invitation_by_token(session, token)
    if invitation is None:
        raise ProblemError(410, "invitation_expired", "this invitation is no longer valid")
    if invitation.email.lower() != user.email.lower():
        raise forbidden("this invitation was sent to a different email address")
    now = datetime.now(UTC)
    existing = await session.get(Membership, (invitation.org_id, user.id))
    if existing is None:
        session.add(
            Membership(
                org_id=invitation.org_id,
                user_id=user.id,
                role=invitation.role,
                created_at=now,
                invited_by=invitation.invited_by,
            )
        )
    invitation.accepted_at = now
    invitation.accepted_by = user.id
    if user.email_verified_at is None:
        user.email_verified_at = now
    await outbox.emit(
        session,
        "core.member.added",
        key=f"{invitation.org_id}:{user.id}",
        org_id=invitation.org_id,
        data={"org_id": invitation.org_id, "user_id": user.id, "role": invitation.role},
    )
    await audit.record(
        session,
        org_id=invitation.org_id,
        product="core",
        actor={"type": "user", "id": user.id},
        action="member.joined",
        subject=user.id,
        meta={"role": invitation.role},
    )
    return await get_org(session, invitation.org_id)


async def revoke_invitation(
    session: AsyncSession, *, org_id: str, actor: User, invitation_id: str
) -> None:
    await require_role(session, org_id, actor.id, MANAGERS)
    invitation = await session.get(Invitation, invitation_id)
    if invitation is None or invitation.org_id != org_id:
        raise not_found("invitation")
    invitation.revoked_at = datetime.now(UTC)


async def _owners(session: AsyncSession, org_id: str) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.org_id == org_id, Membership.role == "owner")
        )
        or 0
    )


async def sole_owned_orgs(session: AsyncSession, user_id: str) -> list[Org]:
    """Open orgs where this person is the only owner: their account cannot be erased (nor can
    they leave) until another member is made an owner or the org is closed."""
    owners = (
        select(Membership.org_id)
        .where(Membership.role == "owner")
        .group_by(Membership.org_id)
        .having(func.count() == 1)
        .subquery()
    )
    return list(
        (
            await session.scalars(
                select(Org)
                .join(Membership, Membership.org_id == Org.id)
                .where(
                    Membership.user_id == user_id,
                    Membership.role == "owner",
                    Org.deleted_at.is_(None),
                    Org.id.in_(select(owners.c.org_id)),
                )
                .order_by(Org.created_at)
            )
        ).all()
    )


async def close_org(session: AsyncSession, *, org_id: str, actor: User) -> Org:
    """An owner closes the org: nobody can reach it any more, open invitations are revoked, its
    open jobs close (``core.job.closed`` each) and products hear ``core.org.closed``. Rows stay
    for the audit trail and billing records."""
    org = await get_org(session, org_id)
    if await require_role(session, org_id, actor.id, ROLES) != "owner":
        raise forbidden("only an owner can close the organization")
    now = datetime.now(UTC)
    org.deleted_at = now
    await session.execute(
        update(Invitation)
        .where(
            Invitation.org_id == org_id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    jobs_closed = await marketplace.close_org_jobs(session, org_id=org.id)
    await outbox.emit(
        session,
        "core.org.closed",
        key=org.id,
        org_id=org.id,
        data={"org_id": org.id, "closed_by": actor.id, "closed_at": now.isoformat()},
    )
    await audit.record(
        session,
        org_id=org.id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="org.closed",
        subject=org.id,
        meta={"jobs_closed": jobs_closed},
    )
    return org


async def change_role(
    session: AsyncSession, *, org_id: str, actor: User, user_id: str, role: str
) -> None:
    actor_role = await require_role(session, org_id, actor.id, MANAGERS)
    if role not in ROLES:
        raise invalid("unknown role", field="role")
    membership = await session.get(Membership, (org_id, user_id))
    if membership is None:
        raise not_found("member")
    if "owner" in (role, membership.role) and actor_role != "owner":
        raise forbidden("only owners can change owner roles")
    if membership.role == "owner" and role != "owner" and await _owners(session, org_id) <= 1:
        raise conflict("an organization needs at least one owner")
    previous = membership.role
    membership.role = role
    await outbox.emit(
        session,
        "core.member.role_changed",
        key=f"{org_id}:{user_id}",
        org_id=org_id,
        data={"org_id": org_id, "user_id": user_id, "role": role, "previous_role": previous},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="member.role_changed",
        subject=user_id,
        meta={"from": previous, "to": role},
    )


async def remove_member(session: AsyncSession, *, org_id: str, actor: User, user_id: str) -> None:
    if actor.id != user_id:
        actor_role = await require_role(session, org_id, actor.id, MANAGERS)
    else:
        actor_role = await role_of(session, org_id, user_id) or ""
    membership = await session.get(Membership, (org_id, user_id))
    if membership is None:
        raise not_found("member")
    if membership.role == "owner":
        if actor_role != "owner":
            raise forbidden("only owners can remove an owner")
        if await _owners(session, org_id) <= 1:
            raise conflict("an organization needs at least one owner")
    await session.delete(membership)
    await session.execute(
        delete(Relation).where(Relation.org_id == org_id, Relation.subject == user_id)
    )
    await outbox.emit(
        session,
        "core.member.removed",
        key=f"{org_id}:{user_id}",
        org_id=org_id,
        data={"org_id": org_id, "user_id": user_id},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="member.removed",
        subject=user_id,
    )


async def authz_check(
    session: AsyncSession, *, org_id: str, user_id: str, relation: str, obj: str
) -> bool:
    user_id = user_id.removeprefix("user:")
    role = await role_of(session, org_id, user_id)
    if role is None or role == "employee":
        return False
    if role in ("owner", "admin", "recruiter"):
        return True
    found = await session.scalar(
        select(Relation.id)
        .where(Relation.org_id == org_id, Relation.subject == user_id, Relation.object == obj)
        .limit(1)
    )
    return found is not None


async def org_relation(
    session: AsyncSession, *, org_id: str, user_id: str, relation: str
) -> tuple[bool, str | None]:
    """A relation on the org itself: ``member`` is any membership, a role name is that role."""
    user_id = user_id.removeprefix("user:")
    role = await role_of(session, org_id, user_id)
    if role is None:
        return False, None
    if relation == "member":
        return True, role
    if relation in ROLES:
        return role == relation or (relation == "admin" and role == "owner"), role
    found = await session.scalar(
        select(Relation.id)
        .where(
            Relation.org_id == org_id,
            Relation.subject == user_id,
            Relation.relation == relation,
            Relation.object == f"org:{org_id}",
        )
        .limit(1)
    )
    return found is not None, role


async def write_relations(
    session: AsyncSession, org_id: str, tuples: list[dict[str, str]], *, delete_: bool
) -> None:
    now = datetime.now(UTC)
    for item in tuples:
        subject, relation, obj = (
            str(item.get("user") or item.get("subject") or "").removeprefix("user:"),
            str(item.get("relation", "")),
            str(item.get("object", "")),
        )
        if not subject or not relation or not obj:
            raise invalid("each tuple needs a subject (user), a relation and an object")
        if delete_:
            await session.execute(
                delete(Relation).where(
                    Relation.org_id == org_id,
                    Relation.subject == subject,
                    Relation.relation == relation,
                    Relation.object == obj,
                )
            )
        else:
            await session.execute(
                insert(Relation)
                .values(
                    org_id=org_id, subject=subject, relation=relation, object=obj, created_at=now
                )
                .on_conflict_do_nothing()
            )


def valid_national_id(value: str) -> bool:
    digits = to_ascii_digits(value).strip()
    if not re.fullmatch(r"\d{11}", digits) or len(set(digits[:10])) == 1:
        return False
    tens = int(digits[9]) + 2
    coefficients = (29, 27, 23, 19, 17, 29, 27, 23, 19, 17)
    total = sum((int(digits[i]) + tens) * coefficients[i] for i in range(10))
    remainder = total % 11
    return int(digits[10]) == (0 if remainder == 10 else remainder)


async def request_verification(
    session: AsyncSession,
    *,
    org_id: str,
    actor: User,
    legal_name: str,
    national_id: str,
    registration_number: str | None,
    website: str | None,
    domain_email: str | None,
    document_file_ids: list[str],
) -> VerificationRequest:
    await require_role(session, org_id, actor.id, MANAGERS)
    digits = to_ascii_digits(national_id).strip()
    if not valid_national_id(digits):
        raise invalid("the national ID (شناسه ملی) is not valid", field="national_id")
    if not legal_name.strip():
        raise invalid("enter the registered legal name", field="legal_name")
    open_request = await session.scalar(
        select(VerificationRequest).where(
            VerificationRequest.org_id == org_id, VerificationRequest.status == "pending"
        )
    )
    if open_request is not None:
        raise conflict("a verification request is already under review")
    request = VerificationRequest(
        id=new_id("ver"),
        org_id=org_id,
        legal_name=legal_name.strip()[:200],
        national_id=digits,
        registration_number=(registration_number or "").strip() or None,
        website=(website or "").strip() or None,
        domain_email=(domain_email or "").strip().lower() or None,
        document_file_ids=document_file_ids,
        status="pending",
        submitted_by=actor.id,
        submitted_at=datetime.now(UTC),
    )
    session.add(request)
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="org.verification_requested",
        subject=request.id,
    )
    return request


async def decide_verification(
    session: AsyncSession,
    rt: Runtime,
    *,
    request_id: str,
    staff: User,
    approve: bool,
    note: str | None,
) -> VerificationRequest:
    request = await session.get(VerificationRequest, request_id)
    if request is None or request.status != "pending":
        raise not_found("verification request")
    now = datetime.now(UTC)
    request.status = "approved" if approve else "rejected"
    request.reviewed_by = staff.id
    request.reviewed_at = now
    request.decision_note = (note or "").strip() or None
    org = await get_org(session, request.org_id)
    if approve:
        org.verified_at = now
        await outbox.emit(
            session, "core.company.verified", key=org.id, org_id=org.id, data={"org_id": org.id}
        )
    submitter = await session.get(User, request.submitted_by)
    if submitter is not None:
        t = Translator(submitter.locale)
        await comms.send_platform_email(
            session,
            rt,
            to=submitter.email,
            name=submitter.name,
            locale=submitter.locale,
            org_id=org.id,
            content=EmailContent(
                subject=t(
                    "email.verification.approved" if approve else "email.verification.rejected",
                    org=org.name,
                ),
                heading=t(
                    "email.verification.approved" if approve else "email.verification.rejected",
                    org=org.name,
                ),
                paragraphs=[
                    t(
                        "email.verification.approved_body"
                        if approve
                        else "email.verification.rejected_body"
                    )
                ]
                + ([request.decision_note] if request.decision_note else []),
                button=(t("email.verification.button"), f"{rt.settings.public_url}/orgs/{org.id}"),
            ),
        )
    await audit.record(
        session,
        org_id=org.id,
        product="core",
        actor={"type": "staff", "id": staff.id},
        action="org.verification_decided",
        subject=request.id,
        meta={"approved": approve},
    )
    return request


async def set_product_roles(
    session: AsyncSession, *, org_id: str, user_id: str, product: str, roles: list[str]
) -> list[str]:
    """Replace a member's roles of one product (its manifest ``roles`` beyond Core's own)."""
    meta = await session.get(Product, product)
    if meta is None:
        raise not_found("product")
    declared = [r for r in meta.roles if r not in ROLES]
    unknown = sorted(set(roles) - set(declared))
    if unknown:
        raise invalid(
            "unknown roles for this product", field="roles", unknown=unknown, allowed=declared
        )
    obj = f"org:{org_id}"
    await session.execute(
        delete(Relation).where(
            Relation.org_id == org_id,
            Relation.subject == user_id,
            Relation.object == obj,
            Relation.relation.in_(declared),
        )
    )
    wanted = sorted(set(roles))
    await write_relations(
        session,
        org_id,
        [{"user": user_id, "relation": r, "object": obj} for r in wanted],
        delete_=False,
    )
    await session.flush()
    return wanted
