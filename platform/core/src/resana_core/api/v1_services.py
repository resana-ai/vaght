import math
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from starlette.datastructures import UploadFile as StarletteUpload

from resana_core.deps import (
    Authed,
    Caller,
    Db,
    IdemHeader,
    OrgHeader,
    OrgHint,
    Rt,
    ServiceCaller,
    UserCaller,
    caller,
    idempotent,
    load_owned,
    org_scope,
)
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.models import (
    Handoff,
    MarketApplication,
    MarketJob,
    Message,
    StoredFile,
)
from resana_core.services import accounts, billing, bot_replies, comms, documents, files, network
from resana_core.services import notify as notify_service

router = APIRouter(prefix="/platform/v1", tags=["services"])


class UsageIn(BaseModel):
    """``unit`` (Kadr, Ahanroba, Moaref), ``metric`` (Fori, Pazira) or ``meter`` (Niroo)."""

    product: str | None = None
    org_id: str | None = None
    tenant: str | None = None
    unit: str | None = None
    metric: str | None = None
    meter: str | None = None
    quantity: float = Field(default=1, gt=0, le=1_000_000)


class RecipientIn(BaseModel):
    user_id: str | None = None
    phone: str | None = None
    email: str | None = None
    chat_id: str | None = None
    locale: str | None = None
    # the product's reference for someone without an account (``employee:pazira:emp_1``); it
    # names them in core.message.* events, which never carry a phone or e-mail
    ref: str | None = Field(default=None, max_length=120)


class NotifyIn(BaseModel):
    """Kadr: rendered ``{user_ids, kind, title, body, link}``. Fori, Moaref, Pazira:
    ``{recipient, template, data, channels, org_id, respect_quiet_hours}``."""

    product: str | None = None
    org_id: str | None = None
    tenant: str | None = None
    user_ids: list[str] | None = Field(default=None, max_length=500)
    user_id: str | None = None
    kind: str | None = Field(default=None, max_length=60)
    title: str | dict[str, str] | None = None
    body: str | dict[str, str] | None = None
    link: str | None = Field(default=None, max_length=1000)
    recipient: RecipientIn | None = None
    template: str | None = Field(default=None, max_length=120)
    data: dict[str, Any] = Field(default_factory=dict)
    channels: list[str] | None = None
    # try the channels other than in_app in order, the next only when one fails
    failover: bool = False
    # the bot connection the telegram and bale parts go through (as on POST /messages)
    connection_id: str | None = Field(default=None, max_length=40)
    respect_quiet_hours: bool = True


class ReadIn(BaseModel):
    ids: list[str] | None = None


class MessageIn(BaseModel):
    """Kadr ``{channel, to, subject, body}``; Ahanroba ``to: {email|phone|profile_id}`` with
    ``kind``, ``ref``, ``from_name``, ``headers``, ``contact_hashes``; Fori ``{channel, chat_id,
    text, buttons}``; Niroo ``{channel, to, text, buttons, priority}``."""

    product: str | None = None
    org_id: str | None = None
    tenant: str | None = None
    channel: str = "email"
    to: str | dict[str, Any] | None = None
    chat_id: str | None = None
    subject: str | None = None
    body: str | None = None
    text: str | None = None
    html: str | None = None
    locale: str | None = None
    recipient_name: str | None = None
    reply_ref: str | None = None
    reply_to: str | None = None
    transactional: bool = True
    retain_recipient: bool = True
    buttons: list[Any] | None = None
    priority: str | None = None
    kind: str | None = Field(default=None, max_length=40)
    ref: str | None = Field(default=None, max_length=120)
    from_name: str | None = Field(default=None, max_length=120)
    headers: dict[str, str] | None = None
    contact_hashes: dict[str, str] | None = None
    connection_id: str | None = None

    def address(self) -> str:
        if self.chat_id:
            return self.chat_id
        if isinstance(self.to, dict):
            key = {"email": "email", "sms": "phone"}.get(self.channel, "chat_id")
            value = self.to.get(key) or self.to.get("chat_id")
            return str(value or "")
        return self.to or ""

    def rows(self) -> list[list[dict[str, str]]]:
        """Buttons as rows: Fori and Niroo send rows, a flat list becomes one button per row."""
        out: list[list[dict[str, str]]] = []
        for item in self.buttons or []:
            row = item if isinstance(item, list) else [item]
            out.append([{str(k): str(v) for k, v in dict(b).items()} for b in row])
        return out


class InboundIn(BaseModel):
    product: str | None = None
    ref: str


class FileIn(BaseModel):
    """``name`` (Kadr, Moaref) or ``filename`` (Fori, Pazira), with an optional ``purpose``."""

    name: str | None = None
    filename: str | None = None
    content_type: str
    size: int
    product: str | None = None
    purpose: str | None = Field(default=None, max_length=80)
    org_id: str | None = None
    tenant: str | None = None


class ParseIn(BaseModel):
    file_id: str
    retain: bool = True
    kind: str = "resume"
    locale: str = "en"


class RenderIn(BaseModel):
    """Kadr ``{html, title}``; Niroo ``{html, file_name}`` (answers with the PDF itself);
    Fori, Moaref, Pazira ``{template, data}`` with a template from the product manifest."""

    html: str | None = None
    title: str | None = None
    template: str | None = Field(default=None, max_length=120)
    data: dict[str, Any] = Field(default_factory=dict)
    file_name: str | None = Field(default=None, max_length=160)
    format: str = "pdf"
    org_id: str | None = None
    tenant: str | None = None
    locale: str | None = None


@router.get("/capabilities")
async def capabilities(who: Authed, rt: Rt) -> dict[str, Any]:
    return {
        "channels": {"email": rt.mailer.configured, "sms": rt.sms is not None},
        **rt.ai.capabilities(),
        "payments": rt.payments is not None,
        "malware_scan": rt.scanner is not None,
        "ocr": documents.ocr_available(rt),
        "storage": rt.storage.name,
    }


@router.get("/entitlements")
async def entitlements(
    who: Authed, session: Db, org: OrgHint, product: str | None = None
) -> dict[str, Any]:
    """``org`` from X-Resana-Org, ``org_id`` (Fori, Moaref, Pazira, Ahanroba) or ``tenant``
    (Niroo). A product reads its own entitlements; Core staff tools may name another."""
    org_id = await org_scope(session, who, org)
    wanted = product if who.kind != "service" else (who.product or product)
    resolved = await billing.resolve_product(session, wanted, who.product)
    return await billing.entitlements(session, org_id, resolved)


@router.post("/usage", status_code=202)
async def usage(
    body: UsageIn, who: ServiceCaller, session: Db, org: OrgHint, key: IdemHeader
) -> dict[str, Any]:
    org_id = await org_scope(session, who, body.org_id or body.tenant or org)
    unit = body.unit or body.metric or body.meter
    if not unit:
        raise invalid("name the usage unit (unit, metric or meter)", field="unit")
    accepted = await billing.record_usage(
        session,
        org_id=org_id,
        product=who.product or "",
        unit=unit[:40],
        quantity=math.ceil(body.quantity),
        key=key,
    )
    return {"accepted": True, "replayed": not accepted}


@router.get("/plans")
async def plans(session: Db, product: str | None = None) -> dict[str, Any]:
    product = await billing.resolve_product(session, product)
    return {
        "items": [
            {
                "id": p.id,
                "plan": p.id.removeprefix(f"{product}-"),
                "name": {"fa": p.name_fa, "en": p.name_en},
                "price_month_irr": p.price_month_irr,
                "price_year_irr": p.price_year_irr,
                "limits": p.limits,
                "default": p.is_default,
            }
            for p in await billing.plans(session, product)
        ]
    }


@router.post("/notifications", status_code=202)
async def notify(
    request: Request,
    body: NotifyIn,
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader,
) -> JSONResponse:
    hinted = body.org_id or body.tenant or org
    org_id = await org_scope(session, who, hinted) if hinted else None
    product = who.product or ""

    async def known(user_id: str) -> bool:
        # a product notifies people it knows: they signed in to it, granted it access, or belong
        # to an org that installed it; anyone else is "not found", as an unknown id would be
        return await accounts.known_to_product(session, user_id.removeprefix("user:"), product)

    async def compute() -> dict[str, Any]:
        if body.recipient is not None or body.template is not None:
            recipient = body.recipient.model_dump() if body.recipient else {}
            if not recipient.get("user_id") and (body.user_id or body.user_ids):
                recipient["user_id"] = body.user_id or (body.user_ids or [""])[0]
            if recipient.get("user_id") and not await known(str(recipient["user_id"])):
                raise ProblemError(404, "not_found", "recipient user not found")
            data = dict(body.data)
            for field, value in (("title", body.title), ("text", body.body), ("link", body.link)):
                if value and field not in data:
                    data[field] = (
                        value
                        if isinstance(value, str)
                        else comms.localized(
                            value, recipient.get("locale") or rt.settings.default_locale
                        )
                    )
            return await notify_service.send(
                session,
                rt,
                product=product,
                org_id=org_id,
                recipient=recipient,
                template=body.template,
                data=data,
                channels=body.channels or ["in_app"],
                respect_quiet_hours=body.respect_quiet_hours,
                kind=body.kind,
                failover=body.failover,
                connection_id=body.connection_id,
            )
        user_ids = list(body.user_ids or ([body.user_id] if body.user_id else []))
        if not user_ids or not body.title:
            raise invalid("send user_ids with a title, or a recipient with a template")
        user_ids = [u for u in user_ids if await known(u)]
        count = await comms.notify_users(
            session,
            rt,
            org_id=org_id,
            product=product,
            user_ids=[u.removeprefix("user:") for u in user_ids],
            kind=body.kind or "notice",
            title=body.title,
            body=body.body,
            link=body.link,
        )
        return {"id": None, "accepted": count}

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"notify:{product}",
        key=key,
        status_code=202,
        compute=compute,
    )


@router.get("/notifications")
async def my_notifications(
    who: UserCaller,
    session: Db,
    org: OrgHint,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    product: str | None = None,
) -> dict[str, Any]:
    """The person's own notifications: every org's, or one org's when the call names it
    (``X-Resana-Org`` or ``org_id``)."""
    items, unread = await comms.list_notifications(
        session, user_id=who.me.id, org_id=org, limit=limit, product=product
    )
    return {
        "items": [
            {
                "id": n.id,
                "org_id": n.org_id,
                "product": n.product,
                "kind": n.kind,
                "title": n.title,
                "body": n.body,
                "link": n.link,
                "created_at": n.created_at.isoformat(),
                "read": n.read_at is not None,
            }
            for n in items
        ],
        "unread": unread,
    }


@router.post("/notifications/read", status_code=204)
async def read_notifications(who: UserCaller, session: Db, body: ReadIn | None = None) -> Response:
    await comms.mark_read(session, user_id=who.me.id, ids=body.ids if body else None)
    return Response(status_code=204)


@router.post("/messages", status_code=202)
async def send_message(
    body: MessageIn, who: ServiceCaller, session: Db, rt: Rt, org: OrgHint, key: IdemHeader
) -> dict[str, Any]:
    hinted = body.org_id or body.tenant or org
    org_id = await org_scope(session, who, hinted) if hinted else None
    if body.channel == "resana_chat":
        if org_id is None:
            raise ProblemError(400, "org_required", "a contact request needs the organization")
        profile_id = (
            str((body.to or {}).get("profile_id") or "") if isinstance(body.to, dict) else ""
        )
        return await network.request_contact(
            session,
            rt,
            org_id=org_id,
            product=who.product or "",
            profile_id=profile_id,
            body=body.body or body.text or "",
            ref=body.ref,
            idempotency_key=f"{who.product}:{key}" if key else None,
        )
    text = body.body if body.body is not None else body.text
    if not text:
        raise invalid("the message needs a body or text", field="body")
    recipient = body.address()
    if not recipient:
        raise invalid("name the recipient (to or chat_id)", field="to")
    if body.connection_id:
        # a bot connection of the org the message is sent for, never another org's, and only
        # to its own channel or to a chat that wrote to it when the caller takes its updates
        await bot_replies.sending_connection(
            session,
            body.connection_id,
            org_id=org_id,
            product=who.product or "",
            channel=body.channel,
            chat=recipient,
        )
    channel_hash = (body.contact_hashes or {}).get(body.channel)
    message = await comms.enqueue(
        session,
        product=who.product or "",
        channel=body.channel,
        to=recipient,
        subject=body.subject,
        body=text,
        html=body.html,
        org_id=org_id,
        locale=body.locale or rt.settings.default_locale,
        recipient_name=body.recipient_name
        or (
            str(body.to.get("name")) if isinstance(body.to, dict) and body.to.get("name") else None
        ),
        reply_ref=body.reply_ref,
        transactional=body.transactional and body.kind not in ("outreach", "campaign", "sequence"),
        retain_recipient=body.retain_recipient,
        idempotency_key=f"{who.product}:{key}" if key else None,
        kind=body.kind,
        ref=body.ref,
        from_name=body.from_name,
        headers=body.headers,
        buttons=body.rows(),
        connection_id=body.connection_id,
        recipient_hash=channel_hash,
        reply_to_message_id=body.reply_to,
    )
    return comms.message_view(message)


@router.get("/messages/{message_id}")
async def message_status(
    message_id: str, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    """Status of an outgoing message, or the text of an inbound reply (``text``): reply events
    carry references only, so products read the words here."""
    message = await session.get(Message, message_id)
    if message is None or (org and message.org_id and message.org_id != org):
        raise not_found("message")
    await load_owned(session, Message, message.id, who, what="message")
    return comms.message_detail(message)


@router.post("/inbound-addresses")
async def inbound(
    body: InboundIn, who: ServiceCaller, session: Db, rt: Rt, org: OrgHeader
) -> dict[str, str]:
    org_id = await org_scope(session, who, org)
    return await comms.inbound_address(
        session, rt, org_id=org_id, product=who.product or "", ref=body.ref
    )


async def _multipart(
    request: Request, who: Caller, session: Db, rt: Rt, org: str | None
) -> tuple[StoredFile, dict[str, Any]]:
    form = await request.form()
    upload = form.get("file")
    if not isinstance(upload, StarletteUpload):
        raise invalid("send the file in the multipart field 'file'", field="file")
    data = await upload.read(rt.settings.max_upload_bytes + 1)
    hinted = str(form.get("org_id") or form.get("tenant") or "") or org
    org_id = await org_scope(session, who, hinted) if hinted else None
    stored = await files.upload_direct(
        session,
        rt,
        org_id=org_id,
        product=who.product_or_core,
        name=upload.filename or "file",
        content_type=upload.content_type or "application/octet-stream",
        data=data,
        owner_user_id=who.user.id if who.user else None,
        purpose=str(form.get("purpose") or "") or None,
    )
    return stored, {k: str(v) for k, v in form.items() if not isinstance(v, StarletteUpload)}


def _audience(who: Caller, wanted: str) -> files.Audience:
    """``for=service``: a link a product's server fetches from inside the cluster or compose
    network (``CORE_INTERNAL_URL``); only a service token asks for one. Links for browsers stay
    on ``CORE_PUBLIC_URL``."""
    if wanted == "service":
        if who.kind != "service":
            raise invalid("for=service is for service tokens", field="for")
        return "service"
    return "browser"


ForQuery = Annotated[
    Literal["browser", "service"],
    Query(alias="for", description="who fetches the link: a browser, or the product's server"),
]


@router.post("/files", status_code=201)
async def create_file(
    request: Request, who: Authed, session: Db, rt: Rt, org: OrgHint, for_: ForQuery = "browser"
) -> Any:
    """JSON ``{name|filename, content_type, size, purpose?}`` opens an upload ticket (PUT the bytes
    to ``upload_url``; ``?for=service`` when the product's server uploads, on
    ``CORE_INTERNAL_URL``); a multipart ``file`` (Niroo) is stored at once."""
    audience = _audience(who, for_)
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        stored, _ = await _multipart(request, who, session, rt, org)
        return {**files.info(stored), "file_id": stored.id, "scan": files.scan_verdict(rt, stored)}
    try:
        body = FileIn.model_validate(await request.json())
    except (ValueError, ValidationError) as exc:
        raise invalid("send {filename, content_type, size} or a multipart file") from exc
    hinted = body.org_id or body.tenant or org
    org_id = await org_scope(session, who, hinted) if hinted else None
    stored, url = await files.create_upload(
        session,
        rt,
        org_id=org_id,
        product=who.product_or_core,
        name=body.filename or body.name or "file",
        content_type=body.content_type,
        size=body.size,
        owner_user_id=who.user.id if who.user else None,
        purpose=body.purpose,
        audience=audience,
    )
    return {
        "id": stored.id,
        "file_id": stored.id,
        "upload_url": url,
        "method": "PUT",
        "expires_at": stored.upload_expires_at.isoformat(),
        "part_size": rt.settings.max_upload_bytes,
        "max_bytes": rt.settings.max_upload_bytes,
    }


@router.post("/files/direct", status_code=201)
async def upload_direct(
    request: Request, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    """Pazira: a multipart ``file`` with ``purpose`` and ``org_id`` → ``{file_id, scan}``."""
    stored, _ = await _multipart(request, who, session, rt, org)
    return {**files.info(stored), "file_id": stored.id, "scan": files.scan_verdict(rt, stored)}


@router.post("/files/scan")
async def scan_file(request: Request, who: ServiceCaller, rt: Rt) -> dict[str, Any]:
    """Ahanroba: scan bytes without keeping them → ``{verdict, signature, engine}``."""
    form = await request.form()
    upload = form.get("file")
    if not isinstance(upload, StarletteUpload):
        raise invalid("send the file in the multipart field 'file'", field="file")
    data = await upload.read(rt.settings.max_upload_bytes + 1)
    if len(data) > rt.settings.max_upload_bytes:
        raise ProblemError(
            413, "too_large", "the file is too large", max_bytes=rt.settings.max_upload_bytes
        )
    return await files.scan_bytes(rt, data)


@router.put("/files/{file_id}/content", status_code=204)
async def upload(
    file_id: str, request: Request, session: Db, rt: Rt, exp: str = "", sig: str = ""
) -> Response:
    if not files.check_signature(file_id, action="put", exp=exp, sig=sig):
        raise ProblemError(403, "invalid_signature", "the upload link is invalid or expired")
    stored = await session.get(StoredFile, file_id, with_for_update=True)
    if stored is None:
        raise ProblemError(404, "not_found", "file not found")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > rt.settings.max_upload_bytes:
            raise ProblemError(
                413, "too_large", "the file is too large", max_bytes=rt.settings.max_upload_bytes
            )
    await files.receive_content(session, rt, stored, bytes(data))
    return Response(status_code=204)


@router.get("/files/{file_id}/content")
async def download(
    file_id: str,
    request: Request,
    session: Db,
    rt: Rt,
    exp: str = "",
    sig: str = "",
    dl: str = "",
) -> Response:
    """A signed link (``exp``/``sig``) or, for services (Niroo), the caller's bearer token."""
    if sig or not request.headers.get("authorization"):
        if not files.check_signature(file_id, action="get", exp=exp, sig=sig):
            raise ProblemError(403, "invalid_signature", "the download link is invalid or expired")
        stored = await files.load(session, file_id)
    else:
        who = await caller(request, rt, session)
        stored = await _file_for(session, who, file_id)
    data = await files.read(rt, stored)
    disposition = (
        "attachment"
        if dl
        or stored.content_type not in ("application/pdf", "image/png", "image/jpeg", "image/webp")
        else "inline"
    )
    return Response(
        data,  # the uploaded bytes, unchanged; a text file's charset says how to read them
        media_type=files.media_type(stored),
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(stored.name)}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


async def _file_for(session: Db, who: Caller, file_id: str, org: str | None = None) -> StoredFile:
    """A file the caller may use, else 404: the person's own, a file of an org they belong to,
    or for a product's service token its own files and the files of applications to its jobs and
    of hand-offs to it, in orgs that installed the product."""
    stored = await files.load(session, file_id)
    if org and stored.org_id not in (None, org):
        raise not_found("file")
    if who.user is not None:
        if stored.owner_user_id == who.me.id:
            return stored
        if stored.org_id is not None:
            return await load_owned(
                session, StoredFile, file_id, who, what="file", product_attr=None
            )
        raise not_found("file")
    linked = stored.product == who.product or (
        await session.scalar(
            select(MarketApplication.id)
            .join(MarketJob, MarketJob.id == MarketApplication.job_id)
            .where(MarketApplication.file_id == file_id, MarketJob.product == who.product)
            .limit(1)
        )
        is not None
        or await session.scalar(
            select(Handoff.id)
            .where(Handoff.file_id == file_id, Handoff.to_product == who.product)
            .limit(1)
        )
        is not None
    )
    if not linked:
        raise not_found("file")
    if stored.org_id is not None:
        await load_owned(session, StoredFile, file_id, who, what="file", product_attr=None)
    return stored


@router.get("/files/{file_id}")
async def file_info(file_id: str, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    return files.info(await _file_for(session, who, file_id, org))


@router.get("/files/{file_id}/text")
async def file_text(file_id: str, who: Authed, session: Db, rt: Rt, org: OrgHint) -> Response:
    """A text file's content as UTF-8 without a byte-order mark: a view for readers, decoded from
    the encoding it was uploaded in (``Resana-Source-Encoding``). The stored file is unchanged;
    ``/files/{id}/content`` serves its bytes."""
    stored = await _file_for(session, who, file_id, org)
    if not files.is_text(stored.content_type):
        raise ProblemError(415, "not_text", "the file is not text")
    text = files.text_of(stored, await files.read(rt, stored))
    return Response(
        text.encode("utf-8"),
        media_type=f"{stored.content_type}; charset=utf-8",
        headers={
            "Resana-Source-Encoding": stored.source_encoding or "",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/files/{file_id}/url")
async def file_url(
    file_id: str,
    who: Authed,
    session: Db,
    rt: Rt,
    org: OrgHint,
    ttl: Annotated[int, Query(ge=30, le=86400)] = 300,
    download: bool = False,
    for_: ForQuery = "browser",
) -> dict[str, Any]:
    """A signed download link: on ``CORE_PUBLIC_URL`` for a browser, or with ``?for=service``
    (service tokens) on ``CORE_INTERNAL_URL`` for the product's own server to fetch."""
    audience = _audience(who, for_)
    stored = await _file_for(session, who, file_id, org)
    url = files.signed_url(rt, stored.id, ttl, download=download, audience=audience)
    return {"url": url, "ttl": ttl, "for": audience}


@router.delete("/files/{file_id}", status_code=204)
async def delete_file(file_id: str, who: Authed, session: Db, rt: Rt, org: OrgHint) -> Response:
    stored = await _file_for(session, who, file_id, org)
    await files.delete(session, rt, stored)
    return Response(status_code=204)


@router.post("/documents/parse")
async def parse(request: Request, who: Authed, session: Db, rt: Rt, org: OrgHint) -> dict[str, Any]:
    """JSON ``{file_id, kind, retain}`` for a stored file, or a multipart ``file`` (Ahanroba)."""
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        stored, fields = await _multipart(request, who, session, rt, org)
        body = ParseIn(
            file_id=stored.id,
            retain=fields.get("retain", "true").lower() not in ("false", "0", "no"),
            kind=fields.get("kind") or "resume",
            locale=fields.get("locale") or rt.settings.default_locale,
        )
    else:
        try:
            body = ParseIn.model_validate(await request.json())
        except (ValueError, ValidationError) as exc:
            raise invalid("send {file_id, kind} or a multipart file") from exc
        stored = await _file_for(session, who, body.file_id, org)
    result = await documents.parse(
        session, rt, stored, product=who.product_or_core, locale=body.locale, kind=body.kind
    )
    if not body.retain:
        await files.delete(session, rt, stored)
    return result


@router.post("/documents/render", response_model=None)
async def render(
    body: RenderIn,
    request: Request,
    who: Authed,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader,
) -> Response:
    hinted = body.org_id or body.tenant or org
    org_id = await org_scope(session, who, hinted) if hinted else None
    if body.format != "pdf":
        raise invalid("only pdf rendering is supported", field="format")
    product = who.product_or_core
    html, title = await documents.html_for(
        session,
        product=product,
        html=body.html,
        template=body.template,
        data=body.data,
        title=body.title or body.file_name,
        locale=body.locale or rt.settings.default_locale,
    )
    if body.file_name or "application/pdf" in request.headers.get("accept", ""):
        pdf = await documents.render_pdf(html)
        name = quote(body.file_name or f"{title}.pdf")
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"},
        )

    async def compute() -> dict[str, Any]:
        return await documents.render(
            session, rt, html=html, title=title, org_id=org_id, product=product
        )

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"render:{product}:{org_id}",
        key=key,
        status_code=200,
        compute=compute,
    )
