"""Outreach and the talent network: sequences, suppressions, the SMS carrier and messenger bot
callbacks, talent search and profiles, a person's own network profile and contact requests, skill normalization,
and batched audit records. Requirement matching (``/match/score``) lives with the AI layer."""

import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from resana_core import audit
from resana_core.deps import (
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
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.kit.lexicon import Kind, canonical_skill, concepts_of
from resana_core.models import Sequence
from resana_core.services import bot_updates, comms, network, outreach, replies

router = APIRouter(prefix="/platform/v1", tags=["outreach"])
callbacks = APIRouter(tags=["callbacks"])


class SequenceStatusIn(BaseModel):
    status: str


class EnrollmentActionIn(BaseModel):
    reason: str | None = None
    not_before: str | None = None


class SuppressionIn(BaseModel):
    org_id: str | None = None
    channel: str | None = None
    contact_hash: str | None = None
    contact_hashes: list[str] = Field(default_factory=list)
    reason: str = "requested"


class ProfileIn(BaseModel):
    headline: str | None = None
    city: str | None = None
    remote_ok: bool = False
    experience_years: Annotated[int | None, Field(ge=0, le=80)] = None
    skills: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    summary: str | None = None
    visible_fields: list[str] = Field(default_factory=list)
    discoverable: bool = False


class DecisionIn(BaseModel):
    decision: str


class SkillsIn(BaseModel):
    skills: list[str] = Field(default_factory=list, max_length=200)


class AuditBatchIn(BaseModel):
    events: list[dict[str, Any]] = Field(default_factory=list)


# Sequences --------------------------------------------------------------------------------------


@router.post("/sequences", status_code=201)
async def create_sequence(
    request: Request,
    body: dict[str, Any],
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader = None,
) -> JSONResponse:
    org_id = await org_scope(session, who, str(body.get("org_id") or org or "") or None)
    product = who.product_or_core

    async def compute() -> dict[str, Any]:
        sequence = await outreach.create(session, rt, org_id=org_id, product=product, payload=body)
        rows = await outreach.enrollments(session, sequence)
        return {
            "id": sequence.id,
            "sequence_id": sequence.id,
            "status": sequence.status,
            "enrollments": [{"ref": e.ref, "enrollment_id": e.id} for e in rows],
        }

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"sequences:{product}",
        key=key,
        status_code=201,
        compute=compute,
    )


@router.get("/sequences/{sequence_id}")
async def get_sequence(
    sequence_id: str, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    sequence = await load_owned(session, Sequence, sequence_id, who, what="sequence", org=org)
    return await outreach.view(session, sequence)


@router.patch("/sequences/{sequence_id}")
async def patch_sequence(
    sequence_id: str, body: SequenceStatusIn, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    sequence = await load_owned(session, Sequence, sequence_id, who, what="sequence", org=org)
    await outreach.set_status(session, sequence, body.status)
    return {"id": sequence.id, "sequence_id": sequence.id, "status": sequence.status}


@router.post("/sequences/{sequence_id}/enrollments/{enrollment_id}/stop")
async def stop_enrollment(
    sequence_id: str,
    enrollment_id: str,
    who: ServiceCaller,
    session: Db,
    org: OrgHint,
    body: EnrollmentActionIn | None = None,
) -> dict[str, Any]:
    sequence = await load_owned(session, Sequence, sequence_id, who, what="sequence", org=org)
    enrollment = await outreach.enrollment_of(session, sequence, enrollment_id)
    outreach.stop(enrollment, (body.reason if body else None) or "stopped")
    return outreach.enrollment_view(enrollment)


@router.post("/sequences/{sequence_id}/enrollments/{enrollment_id}/resume")
async def resume_enrollment(
    sequence_id: str,
    enrollment_id: str,
    who: ServiceCaller,
    session: Db,
    org: OrgHint,
    body: EnrollmentActionIn | None = None,
) -> dict[str, Any]:
    sequence = await load_owned(session, Sequence, sequence_id, who, what="sequence", org=org)
    enrollment = await outreach.enrollment_of(session, sequence, enrollment_id)
    outreach.resume(enrollment, body.not_before if body else None)
    return outreach.enrollment_view(enrollment)


@router.post("/suppressions", status_code=201)
async def suppress(
    body: SuppressionIn, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, body.org_id or org)
    hashes = [h for h in [body.contact_hash, *body.contact_hashes] if h]
    if not hashes:
        raise invalid("contact_hash is required", field="contact_hash")
    if body.channel not in (None, "", "all", *comms.CHANNELS):
        raise invalid("unsupported channel", field="channel")
    channels = await comms.suppress(
        session,
        org_id=org_id,
        channel=body.channel,
        hashes=hashes,
        reason=body.reason,
        product=who.product,
    )
    return {"suppressed": channels, "org_id": org_id, "contact_hashes": hashes}


# The SMS carrier's callback ---------------------------------------------------------------------


async def _params(request: Request) -> dict[str, Any]:
    values: dict[str, Any] = dict(request.query_params)
    kind = request.headers.get("content-type", "")
    if kind.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
        values.update({k: v for k, v in (await request.form()).items() if isinstance(v, str)})
    elif kind.startswith("application/json"):
        body = await request.json()
        if isinstance(body, dict):
            values.update(body)
    return values


@callbacks.post("/webhooks/sms/kavenegar")
async def kavenegar(request: Request, session: Db, rt: Rt) -> dict[str, Any]:
    """Kavenegar posts delivery reports (``messageid`` and ``status``) and incoming SMS (``from``
    and ``message``) here; the URL carries ``CORE_SMS_WEBHOOK_SECRET`` as ``secret``."""
    secret = rt.settings.sms_webhook_secret
    provided = request.query_params.get("secret", "")
    if secret is None or not hmac.compare_digest(secret.get_secret_value(), provided):
        raise ProblemError(403, "forbidden", "the callback secret does not match")
    params = await _params(request)
    if params.get("messageid") and params.get("status") and not params.get("message"):
        try:
            status = int(str(params["status"]))
        except ValueError as exc:
            raise invalid("status must be a number", field="status") from exc
        await replies.sms_report(
            session, rt.settings, provider_ref=str(params["messageid"]), status=status
        )
        return {"ok": True}
    sender, text = str(params.get("from") or ""), str(params.get("message") or "")
    if not sender or not text:
        raise invalid("from and message are required")
    reply = await replies.inbound_sms(session, rt.settings, sender=sender, text=text)
    return {"ok": True, "message_id": reply.id if reply else None}


@callbacks.post("/webhooks/messengers/{connection_id}")
async def messenger_update(connection_id: str, request: Request, session: Db) -> dict[str, Any]:
    """Telegram posts a bot's updates here once Core called ``setWebhook`` for a product's
    connection. ``X-Telegram-Bot-Api-Secret-Token`` must carry the secret Core set, else 401. An
    update already taken (Telegram retries) is answered 200 and not stored again."""
    connection = await bot_updates.authenticate(
        session, connection_id, request.headers.get(bot_updates.SECRET_HEADER)
    )
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > bot_updates.MAX_BODY:
            raise ProblemError(413, "too_large", "the update is too large")
    stored = await bot_updates.receive(session, connection, bytes(body))
    return {"ok": True, "duplicate": not stored}


# The talent network -----------------------------------------------------------------------------


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


@router.get("/search/talent")
async def search_talent(
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    q: str = "",
    skills: str = "",
    roles: str = "",
    city: str = "",
    remote_ok: bool | None = None,
    min_years: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    return await network.search(
        session,
        rt,
        q=q,
        skills=_split(skills),
        roles=_split(roles),
        cities=_split(city),
        remote_ok=remote_ok,
        min_years=min_years,
        limit=limit,
        offset=int(cursor) if cursor and cursor.isdigit() else 0,
        product=who.product_or_core,
    )


@router.get("/profiles/{profile_id}")
async def get_profile(
    profile_id: str, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org) if org else None
    return await network.profile_for_org(session, profile_id, org_id)


def _own(profile: Any) -> dict[str, Any]:
    return {
        **network.visible(profile),
        "headline": profile.headline,
        "city": profile.city,
        "remote_ok": profile.remote_ok,
        "experience_years": profile.experience_years,
        "skills": profile.skills or [],
        "industries": profile.industries or [],
        "summary": profile.summary,
        "discoverable": profile.discoverable,
        "visibility_version": profile.visibility_version,
    }


@router.get("/me/network-profile")
async def my_profile(who: UserCaller, session: Db) -> dict[str, Any]:
    profile = await network.profile_of(session, who.me.id)
    if profile is None:
        raise not_found("profile")
    return _own(profile)


@router.put("/me/network-profile")
async def put_my_profile(body: ProfileIn, who: UserCaller, session: Db, rt: Rt) -> dict[str, Any]:
    profile = await network.upsert_profile(
        session,
        rt,
        who.me,
        network.ProfileInput(
            headline=body.headline,
            city=body.city,
            remote_ok=body.remote_ok,
            experience_years=body.experience_years,
            skills=body.skills,
            industries=body.industries,
            summary=body.summary,
            visible_fields=body.visible_fields,
            discoverable=body.discoverable,
        ),
    )
    return _own(profile)


@router.delete("/me/network-profile", status_code=204)
async def delete_my_profile(who: UserCaller, session: Db) -> None:
    profile = await network.profile_of(session, who.me.id)
    if profile is not None:
        await network.delete_profile(session, profile)


@router.get("/me/contact-requests")
async def my_contact_requests(who: UserCaller, session: Db) -> dict[str, Any]:
    return {"items": await network.my_requests(session, who.me)}


@router.post("/me/contact-requests/{request_id}/decision")
async def decide_contact_request(
    request_id: str, body: DecisionIn, who: UserCaller, session: Db
) -> dict[str, Any]:
    request = await network.decide(session, who.me, request_id, body.decision)
    return {"id": request.id, "status": request.status}


# Skills and audit batches -------------------------------------------------------------


@router.post("/skills/normalize")
async def normalize_skills(body: SkillsIn, who: ServiceCaller) -> dict[str, Any]:
    items = []
    for raw in body.skills:
        key = canonical_skill(raw)
        concept = next((c for c in concepts_of(raw, Kind.SKILL) if c.key == key), None)
        items.append(
            {
                "input": raw,
                "key": key,
                "label_fa": concept.fa if concept else raw,
                "label_en": concept.en if concept else raw,
                "known": concept is not None,
            }
        )
    return {"items": items}


@router.post("/audit", status_code=202)
async def audit_batch(
    body: AuditBatchIn, who: ServiceCaller, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    """Ahanroba's batched audit: ``{events: [{org_id, actor_id, action, target, meta}]}``."""
    events = body.events[: rt.settings.audit_batch_max]
    checked: dict[str, str] = {}
    for raw in events:
        wanted = str(raw.get("org_id") or org or "") or None
        if wanted and wanted not in checked:
            checked[wanted] = await org_scope(session, who, wanted)
        actor = raw.get("actor")
        await audit.record(
            session,
            org_id=wanted,
            product=who.product_or_core,
            actor=dict(actor)
            if isinstance(actor, dict)
            else {"type": "user" if raw.get("actor_id") else "service", "id": raw.get("actor_id")},
            action=str(raw.get("action") or "unknown")[:120],
            subject=str(raw.get("target") or raw.get("subject") or "")[:200] or None,
            meta=dict(raw.get("meta") or raw.get("details") or {}),
        )
    return {"accepted": len(events)}
