from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from resana_core import audit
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
    idempotent,
    load_owned,
    org_scope,
)
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.models import (
    AuditEvent,
    Connection,
    MarketApplication,
    MarketJob,
    Membership,
    MessengerUpdate,
    Org,
    Product,
    WebhookSubscription,
)
from resana_core.services import (
    billing,
    bot_replies,
    bot_updates,
    calendar,
    comms,
    connectors,
    holidays,
    installs,
    marketplace,
    products,
    webhooks,
)
from resana_core.services.orgs import MANAGERS, require_role

router = APIRouter(prefix="/platform/v1", tags=["integrations"])


class ConnectIn(BaseModel):
    """A channel the bot posts to (``messenger_channel``, the default), or a bot that converses
    (``messenger_bot``: no channel; its updates go to the product that connects it)."""

    provider: str
    bot_token: str
    channel: str | None = None
    kind: Literal["messenger_channel", "messenger_bot"] = "messenger_channel"


class FreeBusyIn(BaseModel):
    user_ids: list[str] = Field(max_length=50)
    start: datetime = Field(alias="from")
    end: datetime = Field(alias="to")
    include_off_hours: bool = False


class WebhookIn(BaseModel):
    product: str | None = None
    org_id: str | None = None
    url: str
    events: list[str]
    description: str | None = None


class WebhookPatch(BaseModel):
    url: str | None = None
    events: list[str] | None = None
    description: str | None = None
    active: bool | None = None


class OrgBody(BaseModel):
    org_id: str | None = None


class AuditIn(BaseModel):
    product: str | None = None
    actor: dict[str, Any]
    action: str
    subject: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class AvailabilityIn(BaseModel):
    timezone: str = "Asia/Tehran"
    weekly: dict[str, list[list[str]]]
    time_off: list[dict[str, str]] = Field(default_factory=list)


class ApplicationStatusIn(BaseModel):
    status: str
    product_ref: str | None = None


@router.get("/connections")
async def list_connections(
    who: Authed, session: Db, org: OrgHint, kind: str | None = None
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    rows = await connectors.list_connections(session, org_id, kind)
    return {"items": [connectors.view(c) for c in rows]}


@router.post("/connections", status_code=201)
async def create_connection(
    body: ConnectIn, who: UserCaller, session: Db, rt: Rt, org: OrgHeader
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    if body.kind == connectors.BOT_KIND:
        # a bot that converses is for a product that takes its updates
        if not who.product or bot_updates.hook_url(await session.get(Product, who.product)) is None:
            raise ProblemError(
                422,
                "messenger_hook_required",
                "connect a conversational bot from a product that declares messenger.hook_url",
            )
        connection = await connectors.connect_bot(
            session,
            rt,
            org_id=org_id,
            actor=who.me,
            provider=body.provider,
            token=body.bot_token,
        )
        await bot_updates.register(session, rt, connection, who.product)
        return connectors.view(connection)
    if not body.channel:
        raise invalid("name the channel the bot posts to", field="channel")
    connection = await connectors.connect_messenger(
        session,
        rt,
        org_id=org_id,
        actor=who.me,
        provider=body.provider,
        token=body.bot_token,
        channel=body.channel,
    )
    if who.product:
        # a product that declares a bot hook takes the bot's updates (setWebhook or polling)
        await bot_updates.register(session, rt, connection, who.product)
    return connectors.view(connection)


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: str, who: UserCaller, session: Db, rt: Rt, org: OrgHeader
) -> Response:
    org_id = await org_scope(session, who, org)
    await require_role(session, org_id, who.me.id, MANAGERS)
    connection = await session.get(Connection, connection_id)
    if connection is not None and connection.org_id == org_id and connection.revoked_at is None:
        await bot_updates.unregister(rt, connection)  # while the token is still there
    await connectors.revoke(session, org_id=org_id, actor=who.me, connection_id=connection_id)
    return Response(status_code=204)


@router.post("/connectors/calendar/free_busy")
async def free_busy(
    body: FreeBusyIn, who: ServiceCaller, session: Db, org: OrgHeader
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    members = set(
        await session.scalars(
            select(Membership.user_id).where(
                Membership.org_id == org_id, Membership.user_id.in_(body.user_ids)
            )
        )
    )
    if set(body.user_ids) - members:
        # only the org's own people: anyone else's calendar is not this org's to read
        raise not_found("member")
    return {
        "busy": await calendar.free_busy(
            session,
            org_id=org_id,
            user_ids=body.user_ids,
            start=body.start,
            end=body.end,
            include_off_hours=body.include_off_hours,
        )
    }


class ConnectionMessageIn(BaseModel):
    org_id: str | None = None
    text: str = Field(min_length=1, max_length=4000)
    url: str | None = None
    reply_to: str | None = None
    locale: str | None = None


@router.post("/connectors/{connection_id}/messages")
async def connection_message(
    request: Request,
    connection_id: str,
    body: ConnectionMessageIn,
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader,
) -> JSONResponse:
    org_id = await org_scope(session, who, body.org_id or org)

    async def compute() -> dict[str, Any]:
        return await connectors.post_message(
            session,
            rt,
            org_id=org_id,
            connection_id=connection_id,
            text=body.text,
            url=body.url,
            locale=body.locale,
            product=who.product or "",
        )

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"connection-message:{who.product}:{org_id}:{connection_id}",
        key=key,
        status_code=200,
        compute=compute,
    )


class InlineButtonIn(BaseModel):
    text: str
    callback_data: str | None = None
    url: str | None = None


class KeyboardButtonIn(BaseModel):
    text: str
    request_contact: bool = False


class ReplyIn(BaseModel):
    """A bot's reply to one chat: ``chat_id``, or the ``update_id`` the product took from it."""

    org_id: str | None = None
    chat_id: int | str | None = None
    update_id: int | None = Field(default=None, ge=0)
    text: str = Field(min_length=1, max_length=4096)
    reply_to: int | None = Field(default=None, ge=1)
    buttons: list[list[InlineButtonIn]] | None = Field(default=None, max_length=100)
    keyboard: list[list[KeyboardButtonIn]] | None = Field(default=None, max_length=100)
    remove_keyboard: bool = False


class CallbackAnswerIn(BaseModel):
    org_id: str | None = None
    callback_query_id: str = Field(min_length=1, max_length=80)
    text: str | None = Field(default=None, max_length=200)
    show_alert: bool = False
    cache_time: int = Field(default=0, ge=0, le=86400)


@router.post("/connectors/{connection_id}/replies", status_code=202)
async def bot_reply(
    connection_id: str,
    body: ReplyIn,
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader,
) -> dict[str, Any]:
    """Reply through a conversational bot to a chat whose update the product took."""
    org_id = await org_scope(session, who, body.org_id or org)
    connection = await bot_replies.bot_for(
        session, connection_id=connection_id, org_id=org_id, product=who.product or ""
    )
    to = await bot_replies.chat(
        session,
        connection,
        chat_id=None if body.chat_id is None else str(body.chat_id),
        update_id=body.update_id,
    )
    params = bot_replies.params(
        to,
        buttons=[[b.model_dump(exclude_none=True) for b in row] for row in body.buttons]
        if body.buttons is not None
        else None,
        keyboard=[[b.model_dump() for b in row] for row in body.keyboard]
        if body.keyboard is not None
        else None,
        remove_keyboard=body.remove_keyboard,
        reply_to=body.reply_to,
    )
    message = await bot_replies.reply(
        session,
        rt,
        connection=connection,
        product=who.product or "",
        to=to,
        text=body.text,
        bot_params=params,
        idempotency_key=key,
    )
    return {**comms.message_view(message), "chat_id": to.chat_id, "connection_id": connection.id}


@router.post("/connectors/{connection_id}/callback-answers")
async def bot_callback_answer(
    connection_id: str,
    body: CallbackAnswerIn,
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
) -> dict[str, Any]:
    """Answer a button press (``answerCallbackQuery``) the product took through this bot."""
    org_id = await org_scope(session, who, body.org_id or org)
    connection = await bot_replies.bot_for(
        session, connection_id=connection_id, org_id=org_id, product=who.product or ""
    )
    await bot_replies.answer(
        session,
        rt,
        connection,
        product=who.product or "",
        callback_query_id=body.callback_query_id,
        text=body.text,
        show_alert=body.show_alert,
        cache_time=body.cache_time,
    )
    return {"ok": True}


class PingIn(BaseModel):
    product: str | None = None  # a person names the product; a product pings its own hook


@router.post("/messenger/hook/ping", status_code=202)
async def ping_hook(
    who: Authed, session: Db, rt: Rt, org: OrgHint, body: PingIn | None = None
) -> dict[str, Any]:
    """A test delivery (``{type: ping}``) to a product's bot hook, signed as an update is. The
    product's own service token, or an owner or admin of an org that installed it."""
    if who.kind == "agent":
        raise ProblemError(403, "forbidden", "a person or the product pings a hook, not an agent")
    org_id = await org_scope(session, who, org)
    named = body.product if body else None
    if who.kind == "service":
        product = who.product or ""
        if named and named != product:
            raise ProblemError(403, "forbidden", "a product pings only its own hook")
    else:
        await require_role(session, org_id, who.me.id, MANAGERS)
        product = named or who.product or ""
        if not product:
            raise invalid("name the product whose hook to ping", field="product")
        if not await installs.installed(session, org_id, product):
            raise not_found("product")
    row = await bot_updates.ping(session, rt, org_id=org_id, product=product, actor=who.actor)
    return bot_updates.ping_view(row)


@router.get("/messenger/hook/pings/{ping_id}")
async def hook_ping(ping_id: str, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    """How a ping went: ``delivered`` with the hook's status, or ``dead`` with the error."""
    org_id = await org_scope(session, who, org)
    row = await session.get(MessengerUpdate, ping_id)
    if (
        row is None
        or row.kind != bot_updates.PING
        or row.org_id != org_id
        or (who.kind == "service" and row.product != who.product)
    ):
        raise not_found("ping")
    if who.user is not None:
        await require_role(session, org_id, who.user.id, MANAGERS)
    return bot_updates.ping_view(row)


@router.post("/connectors/{provider}/{action}")
async def connector(
    request: Request,
    provider: str,
    action: str,
    body: dict[str, Any],
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader,
) -> JSONResponse:
    org_id = await org_scope(session, who, str(body.get("org_id") or "") or org)

    async def compute() -> dict[str, Any]:
        return await connectors.run(
            session,
            rt,
            org_id=org_id,
            provider=provider,
            action=action,
            body=body,
            product=who.product or "",
        )

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"connector:{who.product}:{org_id}:{provider}:{action}",
        key=key,
        status_code=200,
        compute=compute,
    )


async def _webhook(session: Db, who: Caller, org_id: str, sub_id: str) -> WebhookSubscription:
    """A subscription of the org; a product's service token reaches its own product's only."""
    sub = await load_owned(
        session, WebhookSubscription, sub_id, who, what="webhook subscription", org=org_id
    )
    if sub.status == "deleted":
        raise not_found("webhook subscription")
    return sub


@router.get("/webhook-subscriptions")
@router.get("/webhooks")
async def list_webhooks(
    who: Authed, session: Db, org: OrgHint, product: str | None = None
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    product = await billing.resolve_product(session, product, who.product)
    rows = (
        await session.scalars(
            select(WebhookSubscription)
            .where(
                WebhookSubscription.org_id == org_id,
                WebhookSubscription.product == product,
                WebhookSubscription.status != "deleted",
            )
            .order_by(WebhookSubscription.created_at)
        )
    ).all()
    return {"items": [webhooks.view(r) for r in rows]}


@router.post("/webhook-subscriptions", status_code=201)
@router.post("/webhooks", status_code=201)
async def create_webhook(
    body: WebhookIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, body.org_id or org)
    sub, secret = await webhooks.create(
        session,
        rt,
        org_id=org_id,
        product=await billing.resolve_product(session, body.product, who.product),
        url=body.url,
        events=body.events,
        actor=who.actor,
        description=body.description,
    )
    return webhooks.view(sub, secret=secret)


@router.patch("/webhook-subscriptions/{sub_id}")
@router.patch("/webhooks/{sub_id}")
async def update_webhook(
    sub_id: str, body: WebhookPatch, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    sub = await _webhook(session, who, org_id, sub_id)
    await webhooks.update(
        session,
        rt,
        sub,
        actor=who.actor,
        url=body.url,
        events=body.events,
        description=body.description,
        active=body.active,
    )
    return webhooks.view(sub)


@router.delete("/webhook-subscriptions/{sub_id}", status_code=204)
@router.delete("/webhooks/{sub_id}", status_code=204)
async def delete_webhook(sub_id: str, who: Authed, session: Db, org: OrgHint) -> Response:
    org_id = await org_scope(session, who, org)
    sub = await _webhook(session, who, org_id, sub_id)
    sub.status = "deleted"
    await audit.record(
        session,
        org_id=org_id,
        product=sub.product,
        actor=who.actor,
        action="webhook.deleted",
        subject=sub.id,
    )
    return Response(status_code=204)


@router.post("/webhook-subscriptions/{sub_id}/test")
@router.post("/webhooks/{sub_id}/test")
async def webhook_test(
    sub_id: str, who: Authed, session: Db, rt: Rt, org: OrgHint, body: OrgBody | None = None
) -> dict[str, Any]:
    org_id = await org_scope(session, who, (body.org_id if body else None) or org)
    sub = await _webhook(session, who, org_id, sub_id)
    return webhooks.delivery_view(await webhooks.send_test(session, rt, sub))


@router.post("/webhook-subscriptions/{sub_id}/rotate-secret")
async def rotate_webhook(sub_id: str, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    sub = await _webhook(session, who, org_id, sub_id)
    return webhooks.view(sub, secret=await webhooks.rotate(session, sub, who.actor))


@router.get("/webhook-subscriptions/{sub_id}/deliveries")
async def webhook_deliveries(sub_id: str, who: Authed, session: Db, org: OrgHint) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    sub = await _webhook(session, who, org_id, sub_id)
    return {"items": [webhooks.delivery_view(d) for d in await webhooks.deliveries(session, sub)]}


@router.post("/jobs", status_code=201)
async def upsert_job(
    body: dict[str, Any], who: ServiceCaller, session: Db, rt: Rt, org: OrgHeader
) -> dict[str, Any]:
    # a closed org answers 409 org_closed (upsert_job), not 404
    org_id = await org_scope(session, who, org, closed_ok=True)
    job = await marketplace.upsert_job(
        session,
        org_id=org_id,
        product=who.product or "",
        body=body,
        public_url=rt.settings.public_url,
    )
    return {
        "id": job.id,
        "status": job.status,
        "url": marketplace.job_url(rt.settings.public_url, job.id),
        "published_at": job.published_at.isoformat() if job.published_at else None,
    }


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str, who: ServiceCaller, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    """The calling product's own job, whatever its status, in an org that installed the product
    (and the org the call names, if any); or the board's public fields of any job open on the
    board. 404 otherwise."""
    job = await session.get(MarketJob, job_id)
    if job is not None and job.product == who.product:
        try:
            await load_owned(session, MarketJob, job.id, who, what="job", org=org, closed_ok=True)
        except ProblemError:
            pass
        else:
            home = await session.get(Org, job.org_id)
            if home is not None:
                return marketplace.owner_view(job, home, rt.settings.public_url)
    found = await marketplace.on_board(session, job_id)
    if found is None:
        raise not_found("job")
    return marketplace.board_view(*found, rt.settings.public_url)


@router.patch("/jobs/{job_id}")
async def patch_job(
    job_id: str, body: dict[str, Any], who: ServiceCaller, session: Db, rt: Rt, org: OrgHeader
) -> dict[str, Any]:
    # a closed org's jobs may still be closed; patch_job refuses anything else with 409
    org_id = await org_scope(session, who, org, closed_ok=True)
    job = await load_owned(session, MarketJob, job_id, who, what="job", org=org_id, closed_ok=True)
    job = await marketplace.patch_job(
        session, org_id=org_id, job_id=job.id, body=body, public_url=rt.settings.public_url
    )
    return {
        "id": job.id,
        "status": job.status,
        "url": marketplace.job_url(rt.settings.public_url, job.id),
    }


async def _application(
    session: Db, who: Caller, application_id: str, org: str | None
) -> MarketApplication:
    """An application to one of the calling product's jobs, in an org that installed it."""
    application = await load_owned(
        session,
        MarketApplication,
        application_id,
        who,
        what="application",
        org=org,
        product_attr=None,
    )
    job = await session.get(MarketJob, application.job_id)
    if job is None or job.product != who.product:
        raise not_found("application")
    return application


@router.get("/applications/{application_id}")
async def get_application(
    application_id: str,
    who: ServiceCaller,
    session: Db,
    org: OrgHeader,
    grant_id: str | None = None,
) -> dict[str, Any]:
    application = await _application(session, who, application_id, org)
    return await marketplace.product_view(
        session, application_id=application.id, org_id=application.org_id, grant_id=grant_id
    )


@router.post("/applications/{application_id}/status")
async def application_status(
    application_id: str, body: ApplicationStatusIn, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    application = await _application(session, who, application_id, org)
    changed = await marketplace.sync_status(
        session,
        product=who.product or "",
        application_id=application.id,
        product_status=body.status,
        product_ref=body.product_ref,
    )
    return {"changed": changed}


@router.get("/reference/holidays")
async def reference_holidays(
    who: Authed, session: Db, year: Annotated[int, Query(ge=1300, le=2100)], region: str = "IR"
) -> dict[str, Any]:
    """``year`` is Gregorian (2026) or Jalali (1405); each item has ``date``, ``jalali``,
    ``title_fa``, ``title_en`` and ``kind`` (official, religious or sudden)."""
    if 1500 <= year < 2000:
        raise invalid("year must be a Jalali (1300-1499) or Gregorian (2000-2100) year")
    return await holidays.for_year(session, year, region)


@router.post("/audit/events", status_code=202)
async def audit_event(
    body: AuditIn, who: ServiceCaller, session: Db, org: OrgHeader
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org) if org else None
    if not body.action:
        raise invalid("action is required", field="action")
    event = await audit.record(
        session,
        org_id=org_id,
        product=who.product or "",
        actor=body.actor,
        action=body.action,
        subject=body.subject,
        meta=body.meta,
    )
    return {"accepted": True, "id": event.id, "hash": event.hash}


@router.get("/audit/events")
async def audit_events(
    who: Authed,
    session: Db,
    org: OrgHeader,
    product: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    query = select(AuditEvent).where(AuditEvent.org_id == org_id)
    if product:
        query = query.where(AuditEvent.product == product)
    rows = (await session.scalars(query.order_by(AuditEvent.id.desc()).limit(limit))).all()
    return {
        "items": [
            {
                "id": r.id,
                "product": r.product,
                "actor": r.actor,
                "action": r.action,
                "subject": r.subject,
                "meta": r.meta,
                "at": r.at.isoformat(),
                "hash": r.hash,
            }
            for r in rows
        ]
    }


@router.put("/products/{product_id}")
async def register_product(
    product_id: str, manifest: dict[str, Any], who: ServiceCaller, session: Db, rt: Rt
) -> dict[str, Any]:
    product = await products.register(
        session,
        rt.settings,
        product_id=product_id,
        client_product=who.product,
        manifest=manifest,
    )
    rt.invalidate_registry()
    return {
        "id": product.id,
        "scopes": [s["name"] for s in product.scopes],
        "webhook_events": product.webhook_events,
        "digest": product.manifest_digest,
    }


@router.get("/products/{product_id}")
async def get_product(product_id: str, session: Db) -> dict[str, Any]:
    product = await session.get(Product, product_id)
    if product is None:
        raise not_found("product")
    return products.view(product)


@router.get("/calendar/availability")
async def my_availability(who: UserCaller, session: Db) -> dict[str, Any]:
    row = await calendar.availability_of(session, who.me)
    return {"timezone": row.timezone, "weekly": row.weekly, "time_off": row.time_off}


@router.put("/calendar/availability")
async def set_availability(body: AvailabilityIn, who: UserCaller, session: Db) -> dict[str, Any]:
    row = await calendar.set_availability(
        session, who.me, weekly=body.weekly, time_off=body.time_off, timezone=body.timezone
    )
    return {"timezone": row.timezone, "weekly": row.weekly, "time_off": row.time_off}
