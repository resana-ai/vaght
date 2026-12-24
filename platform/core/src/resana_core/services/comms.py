import base64
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import contact_hash, random_token, unseal
from resana_core.errors import ProblemError, invalid
from resana_core.i18n import Translator
from resana_core.idempotency import fingerprint, hold, same
from resana_core.kit.ids import new_id
from resana_core.kit.text import normalize_email, normalize_phone, sms_parts
from resana_core.models import (
    Connection,
    Enrollment,
    InboundAddress,
    Message,
    Notification,
    NotificationPreference,
    Org,
    Suppression,
    User,
)
from resana_core.providers.mail import Attachment, MailError, OutgoingMail
from resana_core.providers.messengers import BotApi, MessengerError
from resana_core.providers.sms import SmsError
from resana_core.runtime import Runtime
from resana_core.services import billing
from resana_core.templating import EmailContent, render_email

log = structlog.get_logger(__name__)

CHANNELS = ("email", "sms", "telegram", "bale")
MESSENGERS = ("telegram", "bale")
RETRY_DELAYS = (30, 120, 600, 1800, 3600, 7200)
DEFAULT_EMAIL_KINDS = ("mention", "approval_requested", "offer_decision", "interview_assigned")


def destination(channel: str, to: str) -> str:
    if channel == "email":
        value = normalize_email(to)
    elif channel == "sms":
        value = normalize_phone(to)
    elif channel in MESSENGERS:
        value = to.strip()[:120] or None
    else:
        raise invalid(f"unsupported channel {channel}")
    if not value:
        raise invalid(f"{to!r} is not a valid {channel} destination", field="to")
    return value


async def enqueue(
    session: AsyncSession,
    *,
    product: str,
    channel: str,
    to: str,
    body: str,
    subject: str | None = None,
    html: str | None = None,
    org_id: str | None = None,
    locale: str = "en",
    recipient_name: str | None = None,
    attachments: list[Attachment] | None = None,
    reply_ref: str | None = None,
    transactional: bool = True,
    retain_recipient: bool = True,
    idempotency_key: str | None = None,
    kind: str | None = None,
    ref: str | None = None,
    from_name: str | None = None,
    headers: dict[str, str] | None = None,
    buttons: list[list[dict[str, str]]] | None = None,
    connection_id: str | None = None,
    sequence: dict[str, Any] | None = None,
    recipient_hash: str | None = None,
    not_before: datetime | None = None,
    reply_to_message_id: str | None = None,
    bot_params: dict[str, Any] | None = None,
    notification_id: str | None = None,
    recipient_ref: str | None = None,
    failover_rank: int | None = None,
    standby: bool = False,
) -> Message:
    """Queue one outgoing message; the worker delivers it with retries.

    ``standby`` holds a later channel of a notification's failover chain (``failover_rank``):
    it goes out only when the channel before it fails, not before ``not_before``.

    ``sequence`` carries ``sequence_id``, ``enrollment_id``, ``enrollment_ref`` and ``step`` when
    the message is a step of an outreach sequence. ``recipient_hash`` is the caller's contact hash
    when it differs from Core's own (suppressions are matched on both).
    """
    if channel not in CHANNELS:
        raise invalid(f"unsupported channel {channel}", field="channel")
    address = destination(channel, to)
    digest = fingerprint(
        product=product,
        org_id=org_id,
        channel=channel,
        to=address,
        recipient_ref=recipient_ref,
        subject=subject,
        body=body,
        html=html,
        buttons=buttons or [],
        bot_params=bot_params or None,
        connection_id=connection_id,
    )
    if idempotency_key:
        existing = await keyed(session, idempotency_key, digest)
        if existing is not None:
            return existing
    if channel == "sms" and org_id and not standby:
        await billing.consume(
            session,
            org_id=org_id,
            product=product,
            unit="sms",
            quantity=max(sms_parts(body).parts, 1),
        )
    now = datetime.now(UTC)
    message = Message(
        id=new_id("msg"),
        org_id=org_id,
        product=product,
        channel=channel,
        recipient=address,
        recipient_hash=contact_hash(address),
        recipient_name=recipient_name,
        subject=subject,
        body=body,
        html=html,
        locale=locale,
        attachments=[
            {
                "filename": a.filename,
                "content_type": a.content_type,
                "data": base64.b64encode(a.data).decode(),
                "method": a.inline_method or "",
            }
            for a in attachments or []
        ],
        reply_ref=reply_ref,
        reply_token=new_reply_token(),
        transactional=transactional,
        retain_recipient=retain_recipient,
        status="standby" if standby else "queued",
        attempts=0,
        next_attempt_at=(not_before if standby else max(now, not_before) if not_before else now),
        idempotency_key=idempotency_key,
        idempotency_hash=digest if idempotency_key else None,
        created_at=now,
        direction="outbound",
        kind=kind,
        ref=ref,
        from_name=from_name,
        headers={
            **(headers or {}),
            **({INTERNAL_CONNECTION: connection_id} if connection_id else {}),
        },
        buttons=buttons or [],
        segments=max(sms_parts(body).parts, 1) if channel == "sms" else 1,
        sequence_id=(sequence or {}).get("sequence_id"),
        enrollment_id=(sequence or {}).get("enrollment_id"),
        enrollment_ref=(sequence or {}).get("enrollment_ref"),
        step=(sequence or {}).get("step"),
        reply_to_message_id=reply_to_message_id,
        bot_params=bot_params or None,
        notification_id=notification_id,
        recipient_ref=recipient_ref,
        failover_rank=failover_rank,
    )
    if recipient_hash and recipient_hash != message.recipient_hash:
        message.headers = {**message.headers, INTERNAL_HASH: recipient_hash}
    session.add(message)
    await session.flush()
    if not standby:
        await session.execute(
            text("SELECT pg_notify('platform_messages', :id)"), {"id": message.id}
        )
    return message


INTERNAL_CONNECTION = "x-core-connection"


async def keyed(session: AsyncSession, key: str, digest: str) -> Message | None:
    """The message already queued under ``key``, or None. A key names one message: reused for
    another (a different ``digest``) it is refused, never deduplicated, and logged as an error
    for callers inside Core. Another request with the key waits until this transaction ends."""
    await hold(session, "message-key", key)
    existing = await session.scalar(select(Message).where(Message.idempotency_key == key))
    if existing is not None:
        same(
            existing.idempotency_hash,
            digest,
            what="message",
            key=key,
            product=existing.product,
            message_id=existing.id,
        )
    return existing


INTERNAL_HASH = "x-core-contact-hash"


def new_reply_token() -> str:
    return random_token(12).replace("-", "x").replace("_", "y").lower()[:16]


def refs(message: Message) -> dict[str, Any]:
    """Identifiers every ``core.message.*`` event carries (never the recipient or the text)."""
    return {
        "message_id": message.id,
        "notification_id": message.notification_id,
        "recipient_ref": message.recipient_ref,
        "org_id": message.org_id,
        "product": message.product,
        "channel": message.channel,
        "kind": message.kind,
        "ref": message.ref,
        "reply_ref": message.reply_ref,
        "sequence_id": message.sequence_id,
        "enrollment_id": message.enrollment_id,
        "enrollment_ref": message.enrollment_ref,
        "step": message.step,
    }


def unsubscribed_refs(message: Message) -> dict[str, Any]:
    """What ``core.contact.unsubscribed`` carries about the message the person answered, so the
    product can tell who opted out: contact hashes are keyed by Core and cannot be recomputed."""
    return {
        "message_id": message.id,
        "ref": message.ref,
        "kind": message.kind,
        "sequence_id": message.sequence_id,
        "enrollment_id": message.enrollment_id,
        "enrollment_ref": message.enrollment_ref,
    }


async def is_suppressed(session: AsyncSession, message: Message) -> bool:
    if not message.org_id:
        return False
    hashes = {message.recipient_hash, message.headers.get(INTERNAL_HASH)} - {None, ""}
    found = await session.scalar(
        select(Suppression.contact_hash).where(
            Suppression.org_id == message.org_id,
            Suppression.channel.in_((message.channel, "all")),
            Suppression.contact_hash.in_(hashes),
        )
    )
    return found is not None


async def suppress(
    session: AsyncSession,
    *,
    org_id: str,
    channel: str | None,
    hashes: list[str],
    reason: str,
    product: str | None,
) -> list[str]:
    """Opt contact hashes out of an org's outreach and stop their active enrollments."""
    channels = ["email", "sms", *MESSENGERS] if channel in (None, "", "all") else [str(channel)]
    now = datetime.now(UTC)
    for digest in hashes:
        for ch in channels:
            if await session.get(Suppression, (org_id, ch, digest)) is None:
                session.add(
                    Suppression(
                        org_id=org_id,
                        channel=ch,
                        contact_hash=digest,
                        reason=reason[:80],
                        product=product,
                        created_at=now,
                    )
                )
    reached = set(
        (
            await session.scalars(
                select(Message.enrollment_id).where(
                    Message.org_id == org_id,
                    Message.recipient_hash.in_(hashes),
                    Message.enrollment_id.is_not(None),
                )
            )
        ).all()
    )
    active = (
        await session.scalars(
            select(Enrollment).where(Enrollment.org_id == org_id, Enrollment.status == "active")
        )
    ).all()
    for enrollment in active:
        own = set((enrollment.contact_hashes or {}).values())
        if enrollment.id in reached or set(hashes) & own:
            enrollment.status = "stopped"
            enrollment.stopped_reason = "suppressed"
    await session.flush()
    return channels


async def send_platform_email(
    session: AsyncSession,
    rt: Runtime,
    *,
    to: str,
    locale: str,
    content: EmailContent,
    name: str | None = None,
    attachments: list[Attachment] | None = None,
    org_id: str | None = None,
    retain_recipient: bool = True,
    product: str = "core",
    kind: str | None = None,
    **chain: Any,
) -> Message:
    """An e-mail in Core's layout. ``product`` is who sends it: a product's notice stays the
    product's, so its delivery and failure events go to that product."""
    t = Translator(locale)
    brand = rt.settings.brand_name_fa if t.locale == "fa" else rt.settings.brand_name_en
    text_body, html = render_email(content, t, brand=brand)
    return await enqueue(
        session,
        product=product,
        kind=kind,
        channel="email",
        to=to,
        subject=content.subject,
        body=text_body,
        html=html,
        org_id=org_id,
        locale=t.locale,
        recipient_name=name,
        attachments=attachments,
        retain_recipient=retain_recipient,
        **chain,  # a notification's: notification_id, recipient_ref, failover_rank, standby
    )


async def org_name(session: AsyncSession, org_id: str | None, locale: str) -> str | None:
    if not org_id:
        return None
    org = await session.get(Org, org_id)
    if org is None:
        return None
    return org.name_en if locale == "en" and org.name_en else org.name


async def _deliver_email(session: AsyncSession, rt: Runtime, message: Message) -> str:
    settings = rt.settings
    html = message.html
    if html is None and message.product != "core":
        t = Translator(message.locale)
        brand = settings.brand_name_fa if t.locale == "fa" else settings.brand_name_en
        _, html = render_email(
            EmailContent(
                subject=message.subject or brand,
                heading=message.subject or brand,
                preformatted=message.body,
                org_name=await org_name(session, message.org_id, t.locale),
            ),
            t,
            brand=brand,
        )
    headers = {"Auto-Submitted": "auto-generated"} if message.transactional else {}
    headers.update(
        {
            k: v
            for k, v in (message.headers or {}).items()
            if k.lower().startswith(("list-", "x-")) and not k.lower().startswith("x-core-")
        }
    )
    if not message.transactional and "List-Unsubscribe" not in headers:
        headers["List-Unsubscribe"] = f"<mailto:u-{message.reply_token}@{settings.inbound_domain}>"
    if message.product != "core":
        headers["X-Resana-Product"] = message.product
    mail = OutgoingMail(
        to=message.recipient or "",
        to_name=message.recipient_name,
        from_name=message.from_name,
        subject=message.subject or "",
        text=message.body,
        html=html,
        reply_to=f"r-{message.reply_token}@{settings.inbound_domain}",
        envelope_from=f"b-{message.reply_token}@{settings.inbound_domain}",
        message_id=f"<{message.id}@{settings.inbound_domain}>",
        headers=headers,
        attachments=[
            Attachment(
                filename=a["filename"],
                content_type=a["content_type"],
                data=base64.b64decode(a["data"]),
                inline_method=a.get("method") or None,
            )
            for a in message.attachments
        ],
    )
    return await rt.mailer.send(mail)


async def _deliver_sms(rt: Runtime, message: Message) -> str:
    if rt.sms is None:
        raise SmsError("no SMS provider is configured", permanent=True)
    return await rt.sms.send(message.recipient or "", message.body)


async def _bot_for(
    session: AsyncSession, rt: Runtime, message: Message
) -> tuple[BotApi, Connection | None]:
    """The bot that sends ``message``: the connection it names (never another bot in its place),
    else the org's first channel connection for the messenger, else the product's own bot
    (``CORE_BOT_TOKENS``). A conversational bot only sends what names it."""
    base = (
        rt.settings.telegram_api_url if message.channel == "telegram" else rt.settings.bale_api_url
    )
    connection_id = (message.headers or {}).get(INTERNAL_CONNECTION)
    if not connection_id and message.org_id and message.notification_id:
        # the product converses through its own bot in this org: a notification that names no
        # connection fails rather than going out from another product's or the org's bot
        taken = await session.scalar(
            select(Connection.id)
            .where(
                Connection.org_id == message.org_id,
                Connection.provider == message.channel,
                Connection.kind == "messenger_bot",
                Connection.revoked_at.is_(None),
                Connection.config["updates"]["product"].astext == message.product,
            )
            .limit(1)
        )
        if taken is not None:
            raise MessengerError(
                f"{message.product} takes a {message.channel} bot in this org; name it with "
                "connection_id",
                permanent=True,
                code="no_connection",
            )
    if connection_id or message.org_id:
        query = select(Connection).where(
            Connection.provider == message.channel, Connection.revoked_at.is_(None)
        )
        query = (
            query.where(Connection.id == connection_id, Connection.org_id == message.org_id)
            if connection_id
            else query.where(
                Connection.org_id == message.org_id,
                Connection.status == "active",
                Connection.kind != "messenger_bot",
            )
        )
        connection = await session.scalar(query.order_by(Connection.created_at).limit(1))
        if connection is not None and connection.secret_sealed:
            token = unseal(connection.secret_sealed, purpose="connection", context=connection.id)
            return BotApi(rt.http, message.channel, base, token), connection
        if connection_id:
            raise MessengerError(
                "the bot connection was removed", permanent=True, code="connection_revoked"
            )
    secret = rt.settings.bot_tokens.get(f"{message.product}:{message.channel}")
    if secret is None or not secret.get_secret_value():
        raise MessengerError(
            f"no {message.channel} bot is configured for {message.product}",
            permanent=True,
            code="no_connection",
        )
    return BotApi(rt.http, message.channel, base, secret.get_secret_value()), None


async def _deliver_bot(session: AsyncSession, rt: Runtime, message: Message) -> str:
    bot, connection = await _bot_for(session, rt, message)
    try:
        return await bot.send(
            message.recipient or "",
            message.body,
            buttons=message.buttons or None,
            params=message.bot_params,
        )
    except MessengerError as exc:
        if connection is not None and exc.code == "invalid_token":
            # the bot's token is gone: the connection needs a person (a person blocking the bot
            # fails only this message)
            from resana_core.services import connectors  # here: connectors imports comms

            await connectors.mark_broken(rt, connection, exc, message.product)
        raise


async def dispatch_due(rt: Runtime, *, limit: int = 20) -> int:
    now = datetime.now(UTC)
    handled = 0
    async with rt.sessionmaker() as session, session.begin():
        due = (
            await session.scalars(
                select(Message)
                .where(Message.status.in_(("queued", "retrying")), Message.next_attempt_at <= now)
                .order_by(Message.next_attempt_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for message in due:
            handled += 1
            if not message.transactional and await is_suppressed(session, message):
                message.status = "suppressed"
                message.next_attempt_at = None
                message.failure_reason = "suppressed"
                await _stop_enrollment(session, message, "suppressed")
                if message.failover_rank is not None and await _fail_over(session, message):
                    continue  # the person opted out of this channel: the next one goes out
                data: dict[str, Any] = {
                    **refs(message),
                    "status": "suppressed",
                    "reason": "suppressed",
                }
                if message.failover_rank is not None:
                    data["attempts"] = await _attempts(session, message)
                await outbox.emit(
                    session, "core.message.failed", key=message.id, org_id=message.org_id, data=data
                )
                continue
            message.attempts += 1
            try:
                if message.channel == "email":
                    ref = await _deliver_email(session, rt, message)
                    message.provider = "smtp"
                elif message.channel in MESSENGERS:
                    ref = await _deliver_bot(session, rt, message)
                    message.provider = message.channel
                else:
                    ref = await _deliver_sms(rt, message)
                    message.provider = rt.sms.name if rt.sms else None
            except (MailError, SmsError, MessengerError) as exc:
                code = getattr(exc, "code", None) if isinstance(exc, MessengerError) else None
                await _failed(
                    session,
                    message,
                    str(exc),
                    permanent=exc.permanent,
                    reason=code if code in FAILURE_CODES else None,
                )
                continue
            message.status = "delivered"
            message.provider_ref = ref[:200]
            message.sent_at = message.delivered_at = datetime.now(UTC)
            message.error = None
            if not message.retain_recipient:
                message.recipient = None
            if message.failover_rank is not None:
                await _stand_down(session, message)
            if message.product != "core":
                await outbox.emit(
                    session,
                    "core.message.delivered",
                    key=message.id,
                    org_id=message.org_id,
                    data={**refs(message), "status": "delivered", "provider": message.provider},
                )
    return handled


async def _stop_enrollment(session: AsyncSession, message: Message, reason: str) -> None:
    if not message.enrollment_id:
        return
    enrollment = await session.get(Enrollment, message.enrollment_id)
    if enrollment is not None and enrollment.status == "active":
        enrollment.status = "stopped"
        enrollment.stopped_reason = reason


FAILURE_CODES = frozenset({"no_connection", "connection_revoked"})


async def _failed(
    session: AsyncSession,
    message: Message,
    error: str,
    *,
    permanent: bool,
    reason: str | None = None,
) -> None:
    message.error = error[:1000]
    if permanent or message.attempts > len(RETRY_DELAYS):
        message.status = "failed"
        message.next_attempt_at = None
        message.failure_reason = reason or ("permanent" if permanent else "retries_exhausted")
        log.warning("comms.message_failed", message_id=message.id, error=error[:200])
        if permanent:
            await _stop_enrollment(session, message, "bounced")
        if message.failover_rank is not None and await _fail_over(session, message):
            return  # the next channel goes out; the product hears only if every one fails
        if message.product != "core":
            data: dict[str, Any] = {
                **refs(message),
                "status": "failed",
                "reason": message.failure_reason,
                "bounce": "hard" if permanent else None,
            }
            if message.failover_rank is not None:
                data["attempts"] = await _attempts(session, message)
            await outbox.emit(
                session, "core.message.failed", key=message.id, org_id=message.org_id, data=data
            )
        return
    message.status = "retrying"
    message.next_attempt_at = datetime.now(UTC) + timedelta(
        seconds=RETRY_DELAYS[message.attempts - 1]
    )


async def _chain(session: AsyncSession, message: Message, *statuses: str) -> list[Message]:
    found = await session.scalars(
        select(Message)
        .where(
            Message.notification_id == message.notification_id,
            Message.product == message.product,
            Message.failover_rank.is_not(None),
            Message.id != message.id,
            *([Message.status.in_(statuses)] if statuses else []),
        )
        .order_by(Message.failover_rank)
        .with_for_update()
    )
    return list(found.all())


async def _fail_over(session: AsyncSession, failed: Message) -> bool:
    """The next channel of the notification after ``failed``, released to go out; False when
    none is left."""
    for standby in await _chain(session, failed, "standby"):
        if (standby.failover_rank or 0) < (failed.failover_rank or 0):
            continue
        if standby.channel == "sms" and standby.org_id:
            try:
                await billing.consume(
                    session,
                    org_id=standby.org_id,
                    product=standby.product,
                    unit="sms",
                    quantity=max(standby.segments, 1),
                )
            except ProblemError as exc:
                standby.status, standby.failure_reason = "failed", exc.code[:40]
                standby.error = exc.detail[:1000]
                continue
        now = datetime.now(UTC)
        standby.status = "queued"
        standby.next_attempt_at = max(now, standby.next_attempt_at or now)
        await session.execute(
            text("SELECT pg_notify('platform_messages', :id)"), {"id": standby.id}
        )
        return True
    return False


async def _stand_down(session: AsyncSession, delivered: Message) -> None:
    """A channel reached the person: the channels after it are not needed."""
    for standby in await _chain(session, delivered, "standby"):
        standby.status = "skipped"
        standby.next_attempt_at = None
        standby.recipient = None


async def _attempts(session: AsyncSession, last: Message) -> list[dict[str, Any]]:
    """Every channel the notification tried, in order, with why it failed (no address, no text)."""
    tried = await _chain(session, last, "failed", "suppressed")
    return [
        {"message_id": m.id, "channel": m.channel, "reason": m.failure_reason}
        for m in sorted([*tried, last], key=lambda m: m.failover_rank or 0)
    ]


def localized(value: str | dict[str, str], locale: str) -> str:
    if isinstance(value, str):
        return value
    return value.get(locale) or value.get("en") or next(iter(value.values()), "")


async def notify_users(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str | None,
    product: str,
    user_ids: list[str],
    kind: str,
    title: str | dict[str, str],
    body: str | dict[str, str] | None,
    link: str | None,
) -> int:
    now = datetime.now(UTC)
    users = {
        u.id: u
        for u in (await session.scalars(select(User).where(User.id.in_(user_ids)))).all()
        if u.disabled_at is None
    }
    prefs = {
        p.user_id: p
        for p in (
            await session.scalars(
                select(NotificationPreference).where(NotificationPreference.user_id.in_(users))
            )
        ).all()
    }
    for user in users.values():
        heading = localized(title, user.locale)
        message = localized(body, user.locale) if body else None
        note = Notification(
            id=new_id("ntf"),
            org_id=org_id,
            user_id=user.id,
            product=product,
            kind=kind,
            title=heading,
            body=message,
            link=link,
            created_at=now,
        )
        session.add(note)
        pref = prefs.get(user.id)
        kinds = pref.email_kinds if pref is not None else list(DEFAULT_EMAIL_KINDS)
        if kind in kinds and user.email_verified_at is not None:
            t = Translator(user.locale)
            await send_platform_email(
                session,
                rt,
                to=user.email,
                name=user.name,
                locale=user.locale,
                org_id=org_id,
                content=EmailContent(
                    subject=heading,
                    heading=heading,
                    paragraphs=[message] if message else [],
                    button=(t("email.notification.open"), link) if link else None,
                    footnote=t("email.notification.footnote"),
                    org_name=await org_name(session, org_id, user.locale),
                ),
            )
            note.emailed_at = now
    await session.flush()
    await session.execute(
        text("SELECT pg_notify('platform_notifications', :ids)"), {"ids": ",".join(users)}
    )
    return len(users)


async def list_notifications(
    session: AsyncSession, *, user_id: str, org_id: str | None, limit: int, product: str | None
) -> tuple[list[Notification], int]:
    query = select(Notification).where(Notification.user_id == user_id)
    if org_id:
        query = query.where(Notification.org_id == org_id)
    if product:
        query = query.where(Notification.product == product)
    items = (
        await session.scalars(query.order_by(Notification.created_at.desc()).limit(limit))
    ).all()
    unread = await session.scalar(
        select(func.count()).select_from(query.where(Notification.read_at.is_(None)).subquery())
    )
    return list(items), int(unread or 0)


async def mark_read(session: AsyncSession, *, user_id: str, ids: list[str] | None) -> None:
    stmt = update(Notification).where(
        Notification.user_id == user_id, Notification.read_at.is_(None)
    )
    if ids:
        stmt = stmt.where(Notification.id.in_(ids))
    await session.execute(stmt.values(read_at=datetime.now(UTC)))


async def inbound_address(
    session: AsyncSession, rt: Runtime, *, org_id: str, product: str, ref: str
) -> dict[str, str]:
    existing = await session.scalar(
        select(InboundAddress).where(
            InboundAddress.org_id == org_id,
            InboundAddress.product == product,
            InboundAddress.ref == ref,
            InboundAddress.disabled_at.is_(None),
        )
    )
    if existing is None:
        org = await session.get(Org, org_id)
        if org is None:
            raise ProblemError(404, "not_found", "organization not found")
        local = f"{org.slug[:24]}-{random_token(6).lower().replace('_', '').replace('-', '')[:8]}"
        existing = InboundAddress(
            local_part=local, org_id=org_id, product=product, ref=ref, created_at=datetime.now(UTC)
        )
        session.add(existing)
        await session.flush()
    return {"address": f"{existing.local_part}@{rt.settings.inbound_domain}", "ref": ref}


def message_view(message: Message) -> dict[str, Any]:
    status = "sent" if message.status in ("queued", "retrying") else message.status
    return {
        "id": message.id,
        "message_id": message.id,
        "notification_id": message.notification_id,
        "status": status,
        "channel": message.channel,
        "conversation_ref": None,
    }


def message_detail(message: Message) -> dict[str, Any]:
    inbound = message.direction == "inbound"
    return {
        **message_view(message),
        "org_id": message.org_id,
        "product": message.product,
        "direction": message.direction,
        "kind": message.kind,
        "ref": message.ref,
        "reply_ref": message.reply_ref,
        "error": message.error,
        "attempts": message.attempts,
        "subject": message.subject,
        "text": message.body if inbound else None,
        "body": message.body,
        "sequence_id": message.sequence_id,
        "enrollment_id": message.enrollment_id,
        "enrollment_ref": message.enrollment_ref,
        "step": message.step,
        "reply_to_message_id": message.reply_to_message_id,
        "created_at": message.created_at.isoformat(),
        "sent_at": message.sent_at.isoformat() if message.sent_at else None,
        "delivered_at": message.delivered_at.isoformat() if message.delivered_at else None,
    }
