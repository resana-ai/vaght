"""The Resana talent network: discoverable profiles, talent search and consented contact.

A person chooses to be discoverable and which fields organizations may see. Products (Ahanroba
first) search profiles, and an organization that wants to reach someone sends a contact request
(``POST /messages`` with channel ``resana_chat``). Only when the person accepts does the
organization get a contact grant and see the name and email; they can revoke it at any time.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import contact_hash
from resana_core.errors import ProblemError, conflict, not_found
from resana_core.i18n import Translator
from resana_core.idempotency import fingerprint
from resana_core.kit.ids import new_id
from resana_core.kit.lexicon import Kind, canonical_city, canonical_skill, concepts_of, fold, label
from resana_core.models import (
    ContactGrant,
    ContactRequest,
    Message,
    NetworkProfile,
    Org,
    User,
)
from resana_core.models.network import VISIBLE_FIELDS
from resana_core.providers.embeddings import cosine
from resana_core.runtime import Runtime
from resana_core.services import comms, semantic
from resana_core.templating import EmailContent

log = structlog.get_logger(__name__)
LIST_FIELDS = frozenset({"skills", "industries"})


@dataclass(frozen=True, slots=True)
class ProfileInput:
    headline: str | None
    city: str | None
    remote_ok: bool
    experience_years: int | None
    skills: list[str]
    industries: list[str]
    summary: str | None
    visible_fields: list[str]
    discoverable: bool


def profile_text(p: NetworkProfile) -> str:
    parts = [p.headline or "", p.city or "", " ".join(p.skills or []), " ".join(p.industries or [])]
    parts.append(p.summary or "")
    if p.experience_years is not None:
        parts.append(f"{p.experience_years} years experience")
    return " | ".join(x for x in parts if x)


def _canon(values: list[str]) -> set[str]:
    return {canonical_skill(v) for v in values if v.strip()}


async def profile_of(session: AsyncSession, user_id: str) -> NetworkProfile | None:
    return await session.scalar(select(NetworkProfile).where(NetworkProfile.user_id == user_id))


async def upsert_profile(
    session: AsyncSession, rt: Runtime, user: User, data: ProfileInput
) -> NetworkProfile:
    profile = await profile_of(session, user.id)
    created = profile is None
    if profile is None:
        profile = NetworkProfile(
            id=new_id("prf"),
            user_id=user.id,
            visibility_version=1,
            skills=[],
            industries=[],
            visible_fields=[],
        )
        session.add(profile)
    before = (profile.discoverable, tuple(profile.visible_fields or []))
    profile.headline = (data.headline or "").strip()[:200] or None
    profile.city = (data.city or "").strip()[:120] or None
    profile.remote_ok = data.remote_ok
    profile.experience_years = data.experience_years
    profile.skills = list(dict.fromkeys(s.strip()[:80] for s in data.skills if s.strip()))[:60]
    profile.industries = list(dict.fromkeys(s.strip()[:80] for s in data.industries if s.strip()))[
        :20
    ]
    profile.summary = (data.summary or "").strip()[:1200] or None
    profile.visible_fields = [f for f in VISIBLE_FIELDS if f in data.visible_fields]
    profile.discoverable = data.discoverable
    embedded = await semantic.embed(rt, [profile_text(profile)], product="core")
    profile.embedding = embedded[1][0] if embedded else None
    after = (profile.discoverable, tuple(profile.visible_fields))
    if not created and after != before:
        profile.visibility_version = (profile.visibility_version or 1) + 1
    await session.flush()
    if created or after != before:
        await outbox.emit(
            session,
            "core.profile.visibility_changed",
            key=profile.id,
            data={
                "profile_id": profile.id,
                "visibility": "discoverable" if profile.discoverable else "hidden",
                "visible_fields": profile.visible_fields,
                "visibility_version": profile.visibility_version,
            },
        )
    return profile


async def delete_profile(session: AsyncSession, profile: NetworkProfile) -> None:
    grants = (
        await session.scalars(
            select(ContactGrant).where(
                ContactGrant.profile_id == profile.id, ContactGrant.revoked_at.is_(None)
            )
        )
    ).all()
    for grant in grants:
        await outbox.emit(
            session,
            "core.consent.revoked",
            key=grant.id,
            org_id=grant.org_id,
            data={
                "purpose": "contact_request",
                "profile_id": profile.id,
                "org_id": grant.org_id,
                "grant_id": grant.id,
            },
        )
    await outbox.emit(
        session, "core.profile.deleted", key=profile.id, data={"profile_id": profile.id}
    )
    await session.delete(profile)
    await session.flush()


def visible(
    profile: NetworkProfile, user: User | None = None, granted: bool = False
) -> dict[str, Any]:
    fields = list(profile.visible_fields or [])
    out: dict[str, Any] = {"id": profile.id, "profile_id": profile.id, "visible_fields": fields}
    for name in VISIBLE_FIELDS:
        if name == "name":
            continue
        shown = name in fields or name == "remote_ok"
        out[name] = getattr(profile, name) if shown else ([] if name in LIST_FIELDS else None)
    out["granted"] = granted
    if user is not None and (granted or "name" in fields):
        out["name"] = user.name
    if granted and user is not None:
        out["email"] = user.email
        out["phone"] = user.phone if user.phone_verified_at else None
    return out


async def is_granted(session: AsyncSession, org_id: str | None, profile_id: str) -> bool:
    if not org_id:
        return False
    found = await session.scalar(
        select(ContactGrant.id).where(
            ContactGrant.org_id == org_id,
            ContactGrant.profile_id == profile_id,
            ContactGrant.revoked_at.is_(None),
        )
    )
    return found is not None


async def profile_for_org(
    session: AsyncSession, profile_id: str, org_id: str | None
) -> dict[str, Any]:
    row = (
        await session.execute(
            select(NetworkProfile, User)
            .join(User, User.id == NetworkProfile.user_id)
            .where(NetworkProfile.id == profile_id, User.disabled_at.is_(None))
        )
    ).first()
    if row is None:
        raise not_found("profile")
    profile, user = row
    granted = await is_granted(session, org_id, profile.id)
    if not profile.discoverable and not granted:
        raise not_found("profile")
    return visible(profile, user, granted)


def _city_matches(profile_city: str | None, wanted: set[str]) -> bool:
    if not profile_city:
        return False
    key = canonical_city(profile_city)
    folded = fold(profile_city)
    return any(w == key or fold(w) == folded or fold(label(Kind.CITY, w)) == folded for w in wanted)


async def search(
    session: AsyncSession,
    rt: Runtime,
    *,
    q: str,
    skills: list[str],
    roles: list[str],
    cities: list[str],
    remote_ok: bool | None,
    min_years: int | None,
    limit: int,
    offset: int,
    product: str = "core",
    org_id: str | None = None,
) -> dict[str, Any]:
    settings = rt.settings
    stmt = (
        select(NetworkProfile, User)
        .join(User, User.id == NetworkProfile.user_id)
        .where(NetworkProfile.discoverable.is_(True), User.disabled_at.is_(None))
    )
    if min_years is not None:
        stmt = stmt.where(NetworkProfile.experience_years >= min_years)
    rows = (
        await session.execute(
            stmt.order_by(NetworkProfile.updated_at.desc()).limit(settings.network_search_pool)
        )
    ).all()
    want_skills = _canon(skills) | {c.key for c in concepts_of(q, Kind.SKILL)}
    want_cities = {canonical_city(c) or c for c in cities if c.strip()}
    want_roles = {r for r in roles if r}
    candidates: list[tuple[NetworkProfile, User, float]] = []
    for profile, user in rows:
        if want_cities and not (
            _city_matches(profile.city, want_cities) or (remote_ok and profile.remote_ok)
        ):
            continue
        if remote_ok and not want_cities and not profile.remote_ok:
            continue
        overlap = len(want_skills & _canon(profile.skills or []))
        if want_skills and overlap == 0 and not q.strip():
            continue
        role_keys = {c.key for c in concepts_of(profile.headline or "", Kind.ROLE)}
        role_hit = 1.0 if want_roles and role_keys & want_roles else 0.0
        lexical = (overlap / len(want_skills) if want_skills else 0.0) + 0.5 * role_hit
        candidates.append((profile, user, lexical))
    query = " ".join(x for x in [q, " ".join(skills), " ".join(roles)] if x).strip()
    scores = [0.0] * len(candidates)
    embedded = (
        await semantic.embed(rt, [query], product=product, org_id=org_id)
        if query and candidates
        else None
    )
    if embedded:
        for i, (profile, _, _) in enumerate(candidates):
            if profile.embedding:
                scores[i] = cosine(embedded[1][0], list(profile.embedding))
    weight = settings.network_semantic_weight
    scored = [
        (p, u, round(weight * scores[i] + (1 - weight) * lex, 4))
        for i, (p, u, lex) in enumerate(candidates)
        if not want_skills or lex > 0 or scores[i] >= settings.network_semantic_floor
    ]
    scored.sort(key=lambda x: (-x[2], x[0].id))
    page = scored[offset : offset + limit]
    following = str(offset + limit) if offset + limit < len(scored) else None
    return {
        "items": [visible(p, u) | {"score": s} for p, u, s in page],
        "total": len(scored),
        "next_cursor": following,
    }


async def request_contact(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    product: str,
    profile_id: str,
    body: str,
    ref: str | None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    digest = fingerprint(
        product=product, org_id=org_id, channel="resana_chat", to=profile_id, body=body
    )
    if idempotency_key:
        prior = await comms.keyed(session, idempotency_key, digest)
        if prior is not None:
            request = await session.scalar(
                select(ContactRequest).where(ContactRequest.message_id == prior.id)
            )
            return _request_view(prior, request)
    row = (
        await session.execute(
            select(NetworkProfile, User)
            .join(User, User.id == NetworkProfile.user_id)
            .where(NetworkProfile.id == profile_id, User.disabled_at.is_(None))
        )
    ).first()
    if row is None:
        raise not_found("profile")
    profile, user = row
    if not profile.discoverable and not await is_granted(session, org_id, profile_id):
        raise not_found("profile")
    pending = await session.scalar(
        select(ContactRequest.id).where(
            ContactRequest.org_id == org_id,
            ContactRequest.profile_id == profile_id,
            ContactRequest.status == "pending",
        )
    )
    if pending is not None:
        raise conflict("a contact request to this person is already pending", request_id=pending)
    text = (body or "").strip()[: rt.settings.contact_request_max_chars]
    now = datetime.now(UTC)
    message = Message(
        id=new_id("msg"),
        org_id=org_id,
        product=product,
        channel="resana_chat",
        recipient=None,
        recipient_hash=contact_hash(user.email),
        body=text,
        locale=user.locale,
        reply_token=comms.new_reply_token(),
        transactional=True,
        retain_recipient=False,
        status="delivered",
        attempts=0,
        next_attempt_at=now,
        idempotency_key=idempotency_key,
        idempotency_hash=digest if idempotency_key else None,
        created_at=now,
        sent_at=now,
        delivered_at=now,
        direction="outbound",
        kind="contact_request",
        ref=ref,
        headers={},
        buttons=[],
        segments=1,
    )
    session.add(message)
    request = ContactRequest(
        id=new_id("ctr"),
        org_id=org_id,
        product=product,
        profile_id=profile.id,
        message_id=message.id,
        ref=ref,
        body=text,
        status="pending",
        created_at=now,
        expires_at=now + timedelta(days=rt.settings.contact_request_days),
    )
    session.add(request)
    await session.flush()
    org = await session.get(Org, org_id)
    t = Translator(user.locale)
    org_name = (
        (org.name_en if t.locale == "en" and org and org.name_en else org.name) if org else ""
    )
    await comms.send_platform_email(
        session,
        rt,
        to=user.email,
        name=user.name,
        locale=t.locale,
        org_id=org_id,
        content=EmailContent(
            subject=t("network.request_subject", org=org_name),
            heading=t("network.request_subject", org=org_name),
            paragraphs=[t("network.request_body", org=org_name), text],
            button=(
                t("network.request_review"),
                f"{rt.settings.public_url.rstrip('/')}/account/network#{request.id}",
            ),
            footnote=t("network.request_footnote"),
        ),
    )
    await outbox.emit(
        session,
        "core.contact.requested",
        key=request.id,
        org_id=org_id,
        data={
            "request_id": request.id,
            "message_id": message.id,
            "profile_id": profile.id,
            "org_id": org_id,
            "product": product,
            "ref": ref,
        },
    )
    return _request_view(message, request)


def _request_view(message: Message, request: ContactRequest | None) -> dict[str, Any]:
    return {
        "id": message.id,
        "message_id": message.id,
        "status": message.status,
        "channel": "resana_chat",
        "conversation_ref": request.id if request else None,
        "request_id": request.id if request else None,
        "request_status": request.status if request else None,
    }


async def my_requests(session: AsyncSession, user: User) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(ContactRequest, Org)
            .join(NetworkProfile, NetworkProfile.id == ContactRequest.profile_id)
            .join(Org, Org.id == ContactRequest.org_id)
            .where(NetworkProfile.user_id == user.id)
            .order_by(ContactRequest.created_at.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "org_id": r.org_id,
            "org_name": o.name,
            "product": r.product,
            "body": r.body,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
            "expires_at": r.expires_at.isoformat(),
            "decided_at": r.decided_at.isoformat() if r.decided_at else None,
        }
        for r, o in rows
    ]


async def decide(
    session: AsyncSession, user: User, request_id: str, decision: str
) -> ContactRequest:
    row = (
        await session.execute(
            select(ContactRequest, NetworkProfile)
            .join(NetworkProfile, NetworkProfile.id == ContactRequest.profile_id)
            .where(ContactRequest.id == request_id, NetworkProfile.user_id == user.id)
            .with_for_update(of=ContactRequest)
        )
    ).first()
    if row is None:
        raise not_found("contact request")
    request, profile = row
    now = datetime.now(UTC)
    if decision in ("accept", "decline"):
        if request.status != "pending":
            raise conflict(f"the request is {request.status}")
        if request.expires_at < now:
            request.status = "expired"
            raise ProblemError(410, "expired", "the request has expired")
    if decision == "accept":
        grant = await session.scalar(
            select(ContactGrant).where(
                ContactGrant.org_id == request.org_id, ContactGrant.profile_id == profile.id
            )
        )
        if grant is None:
            grant = ContactGrant(
                id=new_id("cgr"),
                org_id=request.org_id,
                profile_id=profile.id,
                request_id=request.id,
                granted_at=now,
            )
            session.add(grant)
        else:
            grant.revoked_at = None
            grant.request_id = request.id
            grant.granted_at = now
        request.status = "accepted"
        request.decided_at = now
        await session.flush()
        await outbox.emit(
            session,
            "core.consent.granted",
            key=grant.id,
            org_id=request.org_id,
            data={
                "purpose": "contact_request",
                "ref": request.ref,
                "request_id": request.id,
                "message_id": request.message_id,
                "profile_id": profile.id,
                "grant_id": grant.id,
                "org_id": request.org_id,
                "product": request.product,
            },
        )
    elif decision == "decline":
        request.status = "declined"
        request.decided_at = now
        await outbox.emit(
            session,
            "core.message.received",
            key=request.message_id,
            org_id=request.org_id,
            data={
                "kind": "contact_request_declined",
                "ref": request.ref,
                "message_id": request.message_id,
                "request_id": request.id,
                "org_id": request.org_id,
                "product": request.product,
                "channel": "resana_chat",
            },
        )
    elif decision == "revoke":
        grant = await session.scalar(
            select(ContactGrant).where(
                ContactGrant.org_id == request.org_id,
                ContactGrant.profile_id == profile.id,
                ContactGrant.revoked_at.is_(None),
            )
        )
        if grant is None:
            raise conflict("there is no access to revoke")
        grant.revoked_at = now
        request.status = "revoked"
        await outbox.emit(
            session,
            "core.consent.revoked",
            key=grant.id,
            org_id=request.org_id,
            data={
                "purpose": "contact_request",
                "profile_id": profile.id,
                "org_id": request.org_id,
                "grant_id": grant.id,
                "product": request.product,
            },
        )
    else:
        raise ProblemError(422, "validation_error", "decision must be accept, decline or revoke")
    await session.flush()
    return request


async def expire_requests(session: AsyncSession) -> int:
    rows = (
        await session.scalars(
            select(ContactRequest).where(
                ContactRequest.status == "pending", ContactRequest.expires_at < datetime.now(UTC)
            )
        )
    ).all()
    for request in rows:
        request.status = "expired"
    return len(rows)
