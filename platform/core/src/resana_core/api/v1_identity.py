from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from resana_core.deps import (
    Authed,
    Db,
    IdemHeader,
    OrgHint,
    Rt,
    ServiceCaller,
    UserCaller,
    idempotent,
    load_owned,
    org_scope,
)
from resana_core.errors import ProblemError, forbidden, invalid, not_found
from resana_core.kit.text import mask_email, mask_phone
from resana_core.models import (
    DsrRequest,
    Grant,
    Membership,
    Org,
    OrgProduct,
    StoredFile,
    User,
    VerificationRequest,
)
from resana_core.services import accounts, billing, consent, files, oauth, orgs

router = APIRouter(prefix="/platform/v1", tags=["identity"])


class InviteIn(BaseModel):
    email: str
    role: str = "viewer"
    name: str | None = None


class RoleIn(BaseModel):
    role: str


class RelationsIn(BaseModel):
    """``{tuples: [{user, relation, object}]}`` (Kadr) or one ``{subject, relation, object}``."""

    tuples: list[dict[str, str]] | None = None
    subject: str | None = None
    user: str | None = None
    relation: str | None = None
    object: str | None = None
    org_id: str | None = None

    def items(self) -> list[dict[str, str]]:
        if self.tuples is not None:
            return self.tuples
        return [
            {
                "user": self.subject or self.user or "",
                "relation": self.relation or "",
                "object": self.object or "",
            }
        ]


class CheckIn(BaseModel):
    """Kadr ``{user, relation, object}``, Ahanroba ``{user, org, relation}``, Fori/Moaref/Pazira
    ``{subject: "user:<id>", relation, object: "org:<id>"}``."""

    user: str | None = None
    subject: str | None = None
    org: str | None = None
    relation: str = "member"
    object: str | None = None


class OtpIn(BaseModel):
    destination: str
    channel: str | None = None
    purpose: str = "verify"
    bind_hash: str | None = None
    bound_hash: str | None = None
    binding: str | None = None
    locale: str = "en"


class OtpVerifyIn(BaseModel):
    code: str


class GrantIn(BaseModel):
    """Kadr ``{org_id, purpose, user_id|contact, resource, scope}``; Fori/Moaref/Pazira
    ``{subject, audience, purpose, data}``; Niroo ``{subject, purpose, audience: tenant}``."""

    org_id: str | None = None
    audience: str | None = None
    tenant: str | None = None
    purpose: str
    resource: str | None = None
    user_id: str | None = None
    subject: str | None = None
    contact: str | None = None
    scope: list[str] = Field(default_factory=list)
    data: list[str] = Field(default_factory=list)


class VerificationIn(BaseModel):
    legal_name: str
    national_id: str  # شناسه ملی, 11 digits with its check digit
    registration_number: str | None = None
    website: str | None = None
    domain_email: str | None = None
    document_file_ids: list[str] = Field(default_factory=list, max_length=5)


class VerificationDecisionIn(BaseModel):
    approve: bool
    note: str | None = None


class DsrResultIn(BaseModel):
    product: str | None = None
    status: str = "completed"
    summary: dict[str, Any] = Field(default_factory=dict)
    export_file_id: str | None = None


class DsrIn(BaseModel):
    kind: str
    email: str | None = None
    phone: str | None = None


class OrgIn(BaseModel):
    name: str
    name_en: str | None = None
    website: str | None = None
    size: str | None = None
    city: str | None = None
    industry: str | None = None


def org_view(org: Any, plan: str | None = None) -> dict[str, Any]:
    return {
        "id": org.id,
        "name": org.name,
        "name_en": org.name_en,
        "slug": org.slug,
        "plan": plan or "free",
        "verified": org.verified_at is not None,
        "logo_url": None,
        "website": org.website,
        "city": org.city,
        "industry": org.industry,
        "size": org.size,
        "about_fa": org.about_fa,
        "about_en": org.about_en,
        "brand_color": org.brand_color,
    }


@router.get("/me")
async def me(who: UserCaller, session: Db) -> dict[str, Any]:
    return await oauth.userinfo(session, who.me)


@router.get("/me/orgs")
async def my_orgs(who: UserCaller, session: Db) -> dict[str, Any]:
    return {"items": await orgs.my_orgs(session, who.me.id, who.product)}


class PhoneIn(BaseModel):
    phone: str
    locale: str | None = None


class PhoneCodeIn(BaseModel):
    code: str


@router.post("/me/phone", status_code=202)
async def start_phone(body: PhoneIn, who: UserCaller, session: Db, rt: Rt) -> dict[str, Any]:
    """Send a verification code by SMS to the number the signed-in person wants to add."""
    ticket = await accounts.phone_start(session, rt, who.me, phone=body.phone, locale=body.locale)
    return {
        "otp_id": ticket.id,
        "expires_at": ticket.expires_at.isoformat(),
        "destination_masked": mask_phone(ticket.destination),
    }


@router.post("/me/phone/verify")
async def verify_phone(body: PhoneCodeIn, who: UserCaller, session: Db) -> dict[str, Any]:
    try:
        user = await accounts.phone_finish(session, who.me, code=body.code)
    except ProblemError as exc:
        if exc.code == "code_invalid":
            await session.commit()  # the wrong attempt counts
        raise
    return {"phone": user.phone, "phone_verified": True}


@router.post("/orgs", status_code=201)
async def create_org(body: OrgIn, who: UserCaller, session: Db) -> dict[str, Any]:
    org = await orgs.create_org(
        session,
        user=who.me,
        name=body.name,
        name_en=body.name_en,
        website=body.website,
        size=body.size,
        city=body.city,
        industry=body.industry,
        product=who.product,
    )
    return org_view(org)


@router.get("/users/{user_id}")
async def get_user(user_id: str, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    user = await session.get(User, user_id.removeprefix("user:"))
    if user is None or user.disabled_at is not None:
        raise not_found("user")
    query = (
        select(Org, Membership)
        .join(Membership, Membership.org_id == Org.id)
        .where(Membership.user_id == user.id, Org.deleted_at.is_(None))
        .order_by(Membership.created_at)
    )
    if who.kind != "service":
        org_id = await org_scope(session, who, org)
        if await orgs.role_of(session, org_id, user.id) is None:
            raise not_found("user")
        contact = True
    else:
        # a product sees only people it knows, and only their orgs that installed it
        if not await accounts.known_to_product(session, user.id, who.product or ""):
            raise not_found("user")
        contact = True
        query = query.join(
            OrgProduct,
            (OrgProduct.org_id == Org.id) & (OrgProduct.product == (who.product or "")),
        )
    rows = (await session.execute(query)).all()
    return {
        "id": user.id,
        "name": user.name,
        "name_en": (user.profile or {}).get("name_en") or user.name,
        "email": user.email if contact else None,
        "email_verified": user.email_verified_at is not None if contact else None,
        "phone": user.phone if contact else None,
        "phone_verified": user.phone_verified_at is not None if contact else None,
        "locale": user.locale,
        "timezone": user.timezone,
        "avatar_url": None,
        "avatar_color": accounts.avatar_color(user.id),
        "orgs": [{"id": o.id, "name": o.name, "role": m.role, "title": m.title} for o, m in rows]
        if contact
        else [],
    }


@router.get("/orgs/{org_id}")
async def get_org(org_id: str, who: Authed, session: Db) -> dict[str, Any]:
    await org_scope(session, who, org_id)
    org = await orgs.get_org(session, org_id)
    product = await billing.resolve_product(session, None, who.product)
    sub, _ = await billing.subscription(session, org_id, product)
    role = await orgs.role_of(session, org_id, who.user.id) if who.user else None
    return {
        **org_view(org, sub.plan_id.removeprefix(f"{product}-") if sub and sub.plan_id else None),
        "name_fa": org.name,
        "company_verified": org.verified_at is not None,
        "time_zone": str((org.settings or {}).get("time_zone") or "Asia/Tehran"),
        "status": "active",
        "role": role,
    }


@router.get("/orgs/{org_id}/members")
async def members(org_id: str, who: Authed, session: Db) -> dict[str, Any]:
    await org_scope(session, who, org_id)
    return {
        "items": [
            {
                **m,
                "name_en": m.get("name"),
                "department": None,
                "avatar_url": None,
            }
            for m in await orgs.members(session, org_id)
        ]
    }


@router.post("/orgs/{org_id}/invitations", status_code=201)
async def invite(
    org_id: str, body: InviteIn, who: UserCaller, session: Db, rt: Rt
) -> dict[str, Any]:
    await org_scope(session, who, org_id)
    return await orgs.invite(
        session, rt, org_id=org_id, actor=who.me, email=body.email, role=body.role, name=body.name
    )


@router.delete("/orgs/{org_id}/invitations/{invitation_id}", status_code=204)
async def revoke_invitation(
    org_id: str, invitation_id: str, who: UserCaller, session: Db
) -> Response:
    await orgs.revoke_invitation(session, org_id=org_id, actor=who.me, invitation_id=invitation_id)
    return Response(status_code=204)


@router.patch("/orgs/{org_id}/members/{user_id}")
async def change_role(
    org_id: str, user_id: str, body: RoleIn, who: UserCaller, session: Db
) -> dict[str, Any]:
    await orgs.change_role(session, org_id=org_id, actor=who.me, user_id=user_id, role=body.role)
    return {"user_id": user_id, "role": body.role}


@router.delete("/orgs/{org_id}/members/{user_id}", status_code=204)
async def remove_member(org_id: str, user_id: str, who: UserCaller, session: Db) -> Response:
    await orgs.remove_member(session, org_id=org_id, actor=who.me, user_id=user_id)
    return Response(status_code=204)


@router.post("/orgs/{org_id}/close")
async def close_org(org_id: str, who: UserCaller, session: Db) -> dict[str, Any]:
    """An owner closes the org; ``core.org.closed``."""
    org = await orgs.close_org(session, org_id=org_id, actor=who.me)
    closed = org.deleted_at.isoformat() if org.deleted_at else None
    return {"org_id": org.id, "status": "closed", "closed_at": closed}


async def _verification_view(session: Db, org: Org) -> dict[str, Any]:
    latest = await session.scalar(
        select(VerificationRequest)
        .where(VerificationRequest.org_id == org.id)
        .order_by(VerificationRequest.submitted_at.desc())
        .limit(1)
    )
    return {
        "org_id": org.id,
        "company_verified": org.verified_at is not None,
        "verified_at": org.verified_at.isoformat() if org.verified_at else None,
        "request": {
            "id": latest.id,
            "status": latest.status,
            "legal_name": latest.legal_name,
            "submitted_at": latest.submitted_at.isoformat(),
            "reviewed_at": latest.reviewed_at.isoformat() if latest.reviewed_at else None,
            "decision_note": latest.decision_note,
        }
        if latest
        else None,
    }


@router.post("/orgs/{org_id}/verification", status_code=201)
async def request_org_verification(
    org_id: str, body: VerificationIn, who: UserCaller, session: Db
) -> dict[str, Any]:
    """An owner or admin asks Resana to verify the company (the org page's form, as an API)."""
    await org_scope(session, who, org_id)
    for file_id in body.document_file_ids:
        stored = await session.get(StoredFile, file_id)
        if stored is None or stored.org_id != org_id or stored.deleted_at is not None:
            # a file of this org, never another's (404 alike for both, so ids cannot be probed)
            raise not_found("file")
    await orgs.request_verification(
        session,
        org_id=org_id,
        actor=who.me,
        legal_name=body.legal_name,
        national_id=body.national_id,
        registration_number=body.registration_number,
        website=body.website,
        domain_email=body.domain_email,
        document_file_ids=body.document_file_ids,
    )
    await session.flush()
    return await _verification_view(session, await orgs.get_org(session, org_id))


@router.get("/orgs/{org_id}/verification")
async def org_verification(org_id: str, who: Authed, session: Db) -> dict[str, Any]:
    if not (who.user is not None and who.user.is_staff):
        await org_scope(session, who, org_id)
    return await _verification_view(session, await orgs.get_org(session, org_id))


@router.post("/admin/orgs/{org_id}/verification")
async def decide_org_verification(
    org_id: str, body: VerificationDecisionIn, who: UserCaller, session: Db, rt: Rt
) -> dict[str, Any]:
    """Resana staff approve or reject the org's pending request (the admin page, as an API)."""
    if not who.me.is_staff:
        raise forbidden("only Resana staff decide company verification")
    pending = await session.scalar(
        select(VerificationRequest).where(
            VerificationRequest.org_id == org_id, VerificationRequest.status == "pending"
        )
    )
    if pending is None:
        raise not_found("pending verification request")
    await orgs.decide_verification(
        session, rt, request_id=pending.id, staff=who.me, approve=body.approve, note=body.note
    )
    await session.flush()
    return await _verification_view(session, await orgs.get_org(session, org_id))


def _org_object(value: str | None) -> str | None:
    return value.removeprefix("org:") if value and value.startswith("org:") else None


@router.post("/authz/check")
async def authz_check(body: CheckIn, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    user_id = (body.user or body.subject or "").removeprefix("user:")
    if not user_id:
        raise invalid("name the user to check", field="user")
    if who.kind != "service" and who.sub != user_id:
        raise forbidden("users can only check their own access")
    on_org = _org_object(body.object)
    org_id = org or body.org or on_org
    if not org_id:
        raise ProblemError(400, "org_required", "name the organization")
    org_row = await session.get(Org, org_id)
    user = await session.get(User, user_id)
    if org_row is None or org_row.deleted_at is not None or user is None or user.disabled_at:
        return {"allowed": False, "role": None}
    if who.user is None:
        await org_scope(session, who, org_id)  # a product asks only about orgs that installed it
    if body.object is None or on_org == org_id:
        allowed, role = await orgs.org_relation(
            session, org_id=org_id, user_id=user_id, relation=body.relation
        )
        return {"allowed": allowed, "role": role}
    role = await orgs.role_of(session, org_id, user_id)
    allowed = await orgs.authz_check(
        session, org_id=org_id, user_id=user_id, relation=body.relation, obj=body.object
    )
    return {"allowed": allowed, "role": role}


def _relation_org(body: RelationsIn, org: str | None) -> str | None:
    if org or body.org_id:
        return org or body.org_id
    return next((o for o in (_org_object(t.get("object")) for t in body.items()) if o), None)


@router.post("/authz/relations", status_code=204)
async def write_relations(
    body: RelationsIn, who: ServiceCaller, session: Db, org: OrgHint
) -> Response:
    org_id = await org_scope(session, who, _relation_org(body, org))
    await orgs.write_relations(session, org_id, body.items(), delete_=False)
    return Response(status_code=204)


@router.delete("/authz/relations", status_code=204)
async def delete_relations(
    body: RelationsIn, who: ServiceCaller, session: Db, org: OrgHint
) -> Response:
    org_id = await org_scope(session, who, _relation_org(body, org))
    await orgs.write_relations(session, org_id, body.items(), delete_=True)
    return Response(status_code=204)


@router.post("/otp", status_code=201)
async def send_otp(body: OtpIn, who: ServiceCaller, session: Db, rt: Rt) -> dict[str, Any]:
    channel = body.channel or ("email" if "@" in body.destination else "sms")
    if channel not in ("sms", "email"):
        raise ProblemError(422, "validation_error", "channel must be sms or email")
    ticket = await accounts.issue_code(
        session,
        rt,
        purpose=f"{who.product}:{body.purpose}"[:40],
        channel=channel,
        destination=body.destination,
        locale=body.locale,
        bind_hash=body.bind_hash or body.bound_hash or body.binding,
        product=who.product,
        ttl_minutes=rt.settings.otp_ttl_minutes,
    )
    masked = (
        mask_email(ticket.destination) if channel == "email" else mask_phone(ticket.destination)
    )
    return {
        "id": ticket.id,
        "otp_id": ticket.id,
        "expires_at": ticket.expires_at.isoformat(),
        "expires_in": rt.settings.otp_ttl_minutes * 60,
        "channel": ticket.channel,
        "destination_masked": masked,
        "sent_to": masked,
    }


@router.post("/otp/{otp_id}/verify")
async def verify_otp(
    otp_id: str, body: OtpVerifyIn, who: ServiceCaller, session: Db, rt: Rt
) -> dict[str, Any]:
    if not await accounts.ticket_exists(session, otp_id=otp_id, product=who.product):
        raise not_found("code")
    try:
        ticket, attempts_left = await accounts.verify_ticket(
            session, otp_id=otp_id, code=body.code, product=who.product
        )
    except ProblemError as exc:
        reason = {410: "expired", 429: "too_many_attempts"}.get(exc.status)
        if reason is None:
            raise
        return {"verified": False, "reason": reason, "attempts_left": 0}
    if ticket is None:
        return {"verified": False, "reason": "invalid_code", "attempts_left": attempts_left}
    step_up = await rt.keys.sign(
        {
            "sub": ticket.destination_hash,
            "aud": [who.product or "resana"],
            "purpose": ticket.purpose,
            "bind": ticket.bind_hash,
            "otp_id": ticket.id,
        },
        600,
    )
    return {"verified": True, "step_up_token": step_up, "bound_hash": ticket.bind_hash}


@router.post("/grants", status_code=201)
async def create_grant(
    request: Request, body: GrantIn, who: ServiceCaller, session: Db, org: OrgHint, key: IdemHeader
) -> Any:
    # ``user:<id>`` (or a bare id, or user_id) names an account; any other ``kind:…`` subject is
    # the product's own reference (``hire:fori:<id>``) and needs the person's verified contact.
    raw = body.user_id or body.subject or ""
    is_user = bool(body.user_id) or raw.startswith("user:") or (bool(raw) and ":" not in raw)
    subject = raw.removeprefix("user:") if is_user else None
    subject_ref = raw if raw and not is_user else None
    if subject_ref and not body.contact:
        raise invalid("a subject that is not a Resana user needs contact", field="contact")
    org_id = await org_scope(session, who, body.org_id or body.tenant or org or body.audience)
    if subject and await session.get(User, subject) is None:
        raise not_found("user")

    async def compute() -> dict[str, Any]:
        grant = await consent.create_grant(
            session,
            org_id=org_id,
            product=who.product or "",
            purpose=body.purpose[:40],
            resource=body.resource,
            user_id=subject,
            contact=body.contact,
            subject_ref=subject_ref,
            scope=body.scope or body.data,
        )
        return {
            "id": grant.id,
            "grant_id": grant.id,
            "subject": f"user:{subject}" if subject else subject_ref,
            "created_at": grant.created_at.isoformat(),
        }

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"grant:{who.product}:{org_id}",
        key=key,
        status_code=201,
        compute=compute,
    )


@router.delete("/grants/{grant_id}", status_code=204)
async def revoke_grant(grant_id: str, who: ServiceCaller, session: Db, org: OrgHint) -> Response:
    grant = await load_owned(session, Grant, grant_id, who, what="grant", org=org)
    await consent.revoke(session, grant)
    return Response(status_code=204)


@router.get("/grants/check")
async def check_grant(
    grant_id: str, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    """Whether the calling product's grant is live. Another product's grant, or one in an org
    that does not have the product installed, reads as unknown (``valid: false``)."""
    grant = await consent.check(session, grant_id)
    if grant is not None:
        try:
            await load_owned(session, Grant, grant.id, who, what="grant", org=org)
        except ProblemError:
            grant = None
    return {
        "grant_id": grant_id,
        "valid": grant is not None,
        "purpose": grant.purpose if grant else None,
    }


@router.post("/dsr/{dsr_id}/result", status_code=202)
async def dsr_result(
    dsr_id: str, body: DsrResultIn, who: ServiceCaller, session: Db, rt: Rt
) -> dict[str, Any]:
    summary = dict(body.summary)
    if body.export_file_id:
        # the product's own export file, never another product's
        stored = await session.get(StoredFile, body.export_file_id)
        if stored is None or stored.product != who.product or stored.deleted_at is not None:
            raise not_found("file")
        summary["export_file_id"] = body.export_file_id
    request = await consent.record_result(
        session,
        rt,
        dsr_id=dsr_id,
        product=who.product or "",
        status=body.status,
        summary=summary,
    )
    return {"accepted": True, "status": request.status}


def _dsr_view(rt: Rt, r: DsrRequest) -> dict[str, Any]:
    return {
        "id": r.id,
        "dsr_id": r.id,
        "kind": r.kind,
        "status": r.status,
        "created_at": r.created_at.isoformat(),
        "erase_after": r.erase_after.isoformat() if r.erase_after else None,
        "cancelled_at": r.cancelled_at.isoformat() if r.cancelled_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        "export_url": files.signed_url(rt, r.export_file_id, 600, download=True)
        if r.export_file_id
        else None,
        "products": sorted(r.results),
        "note": r.note,
    }


@router.post("/me/dsr", status_code=202)
async def my_dsr(
    request: Request, body: DsrIn, who: UserCaller, session: Db, rt: Rt, key: IdemHeader
) -> Any:
    """``access`` fans out at once; ``delete`` is ``scheduled`` until ``erase_after``
    (``CORE_DSR_ERASE_AFTER_HOURS``) and can be cancelled until then. 409 ``sole_owner`` lists
    the orgs the caller must hand over or close first."""
    user = who.me

    async def compute() -> dict[str, Any]:
        request = await consent.request_dsr(session, rt, kind=body.kind, user=user)
        return _dsr_view(rt, request)

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"dsr:{user.id}",
        key=key,
        status_code=202,
        compute=compute,
    )


@router.get("/me/dsr")
async def my_dsr_list(who: UserCaller, session: Db, rt: Rt) -> dict[str, Any]:
    rows = (
        await session.scalars(
            select(DsrRequest)
            .where(DsrRequest.user_id == who.me.id)
            .order_by(DsrRequest.created_at.desc())
        )
    ).all()
    return {"items": [_dsr_view(rt, r) for r in rows]}


@router.post("/me/dsr/{dsr_id}/cancel")
async def cancel_my_dsr(dsr_id: str, who: UserCaller, session: Db, rt: Rt) -> dict[str, Any]:
    """Cancel an account deletion that is still waiting out its grace window."""
    return _dsr_view(rt, await consent.cancel_dsr(session, user=who.me, dsr_id=dsr_id))
