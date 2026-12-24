from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.crypto import seal, unseal
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.i18n import Translator
from resana_core.kit.ids import new_id
from resana_core.models import CalendarEvent, Connection, ExternalPost, User
from resana_core.providers.messengers import BotApi, EitaaApi, MessengerError
from resana_core.runtime import Runtime
from resana_core.services import calendar
from resana_core.services.orgs import MANAGERS, require_role

CHANNEL_KIND = "messenger_channel"  # posts to one channel the bot administers
BOT_KIND = "messenger_bot"  # converses: replies to the chats that write to it, no channel
BOT_PROVIDERS = ("telegram", "bale")  # Eitaa's bots receive nothing

MESSENGERS = {
    "telegram": {
        "kind": CHANNEL_KIND,
        "label_fa": "کانال تلگرام",
        "label_en": "Telegram channel",
    },
    "bale": {"kind": CHANNEL_KIND, "label_fa": "کانال بله", "label_en": "Bale channel"},
    "eitaa": {"kind": CHANNEL_KIND, "label_fa": "کانال ایتا", "label_en": "Eitaa channel"},
}


def view(connection: Connection) -> dict[str, Any]:
    return {
        "id": connection.id,
        "provider": connection.provider,
        "kind": connection.kind,
        "status": connection.status,
        "display_name": connection.display_name,
        "partnership": False,
        "config": {
            k: v
            for k, v in connection.config.items()
            if k in ("username", "title", "bot_username", "chat_id")
        },
        "last_error": connection.last_error,
        # which product takes the bot's updates, and whether Core gets them by webhook or polling
        "updates": {
            k: v
            for k, v in (connection.config.get("updates") or {}).items()
            if k in ("product", "mode")
        }
        or None,
        "channels": [
            {
                "chat_id": connection.config.get("chat_id"),
                "title": connection.config.get("title"),
                "username": connection.config.get("username"),
            }
        ]
        if connection.config.get("chat_id")
        else [],
        "verified_at": connection.verified_at.isoformat() if connection.verified_at else None,
        "created_at": connection.created_at.isoformat() if connection.created_at else None,
    }


def bot_api(rt: Runtime, connection: Connection) -> BotApi | EitaaApi:
    token = unseal(connection.secret_sealed or "", purpose="connection", context=connection.id)
    return _probe(rt, connection.provider, token)


def _probe(rt: Runtime, provider: str, token: str) -> BotApi | EitaaApi:
    if provider == "telegram":
        return BotApi(rt.http, "telegram", rt.settings.telegram_api_url, token)
    if provider == "bale":
        return BotApi(rt.http, "bale", rt.settings.bale_api_url, token)
    return EitaaApi(rt.http, rt.settings.eitaa_api_base, token)


async def list_connections(
    session: AsyncSession, org_id: str, kind: str | None = None
) -> list[Connection]:
    query = select(Connection).where(Connection.org_id == org_id, Connection.revoked_at.is_(None))
    if kind:
        query = query.where(Connection.kind == kind)
    return list((await session.scalars(query.order_by(Connection.created_at))).all())


async def post_message(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    connection_id: str,
    text: str,
    product: str,
    url: str | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    """Fori: post to the channel behind one connection (a job to a Bale/Telegram channel)."""
    connection = await session.get(Connection, connection_id)
    if connection is None or connection.org_id != org_id or connection.revoked_at is not None:
        raise not_found("connection")
    if connection.provider not in MESSENGERS:
        raise ProblemError(409, "unsupported", f"{connection.provider} does not take messages")
    if connection.kind == BOT_KIND:
        raise ProblemError(
            409,
            "not_a_channel",
            "a conversational bot has no channel; reply to a chat with "
            "POST /connectors/{connection_id}/replies",
        )
    result = await _messenger_action(
        session,
        rt,
        org_id,
        connection.provider,
        "post",
        {"connection_id": connection.id, "text": text, "url": url, "locale": locale},
        product,
    )
    return {"id": result["external_ref"], **result}


async def connect_messenger(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    actor: User,
    provider: str,
    token: str,
    channel: str,
) -> Connection:
    await require_role(session, org_id, actor.id, MANAGERS)
    if provider not in MESSENGERS:
        raise invalid(f"unknown provider {provider}", field="provider")
    token = token.strip()
    channel = channel.strip()
    if not token or not channel:
        raise invalid("bot token and channel are required")
    if not channel.startswith("@") and not channel.lstrip("-").isdigit():
        channel = f"@{channel}"
    try:
        info = await _probe(rt, provider, token).verify(channel)
    except MessengerError as exc:
        raise ProblemError(422, f"connection_{exc.code}", str(exc)) from exc
    config = {
        "chat_id": info.chat_id,
        "username": info.username,
        "title": info.title,
        "bot_username": info.bot_username,
    }
    if info.bot_id:
        config["bot_id"] = info.bot_id
    return await _create(
        session,
        org_id=org_id,
        actor=actor,
        provider=provider,
        kind=CHANNEL_KIND,
        title=info.title,
        config=config,
        token=token,
    )


async def connect_bot(
    session: AsyncSession, rt: Runtime, *, org_id: str, actor: User, provider: str, token: str
) -> Connection:
    """A bot that converses (``messenger_bot``): no channel, so ``getMe`` is all it is checked
    with. Its updates go to the product that connects it (``bot_updates.register``)."""
    await require_role(session, org_id, actor.id, MANAGERS)
    if provider not in BOT_PROVIDERS:
        raise invalid(f"{provider} bots cannot converse; use telegram or bale", field="provider")
    token = token.strip()
    if not token:
        raise invalid("the bot token is required", field="bot_token")
    api = _probe(rt, provider, token)
    assert isinstance(api, BotApi)  # noqa: S101 (telegram and bale)
    try:
        bot = await api.me()
    except MessengerError as exc:
        raise ProblemError(422, f"connection_{exc.code}", str(exc)) from exc
    title = bot.name or f"@{bot.username}"
    return await _create(
        session,
        org_id=org_id,
        actor=actor,
        provider=provider,
        kind=BOT_KIND,
        title=title,
        config={"bot_id": bot.id, "bot_username": bot.username, "title": title},
        token=token,
    )


async def _create(
    session: AsyncSession,
    *,
    org_id: str,
    actor: User,
    provider: str,
    kind: str,
    title: str,
    config: dict[str, Any],
    token: str,
) -> Connection:
    connection = Connection(
        id=new_id("conn"),
        org_id=org_id,
        provider=provider,
        kind=kind,
        display_name=title[:160],
        status="active",
        config=config,
        created_by=actor.id,
        verified_at=datetime.now(UTC),
    )
    connection.secret_sealed = seal(token, purpose="connection", context=connection.id)
    session.add(connection)
    await session.flush()
    await outbox.emit(
        session,
        "core.connection.created",
        key=connection.id,
        org_id=org_id,
        data={"connection_id": connection.id, "provider": provider, "kind": connection.kind},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="connection.created",
        subject=connection.id,
        meta={"provider": provider, "kind": kind},
    )
    return connection


async def revoke(session: AsyncSession, *, org_id: str, actor: User, connection_id: str) -> None:
    await require_role(session, org_id, actor.id, MANAGERS)
    connection = await session.get(Connection, connection_id)
    if connection is None or connection.org_id != org_id:
        raise not_found("connection")
    connection.status = "revoked"
    connection.revoked_at = datetime.now(UTC)
    connection.secret_sealed = None
    await outbox.emit(
        session,
        "core.connection.revoked",
        key=connection.id,
        org_id=org_id,
        data={"connection_id": connection.id, "provider": connection.provider},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor={"type": "user", "id": actor.id},
        action="connection.revoked",
        subject=connection.id,
    )


async def _connection_for(
    session: AsyncSession, org_id: str, provider: str, connection_id: str | None
) -> Connection:
    query = select(Connection).where(
        Connection.org_id == org_id,
        Connection.provider == provider,
        Connection.kind != BOT_KIND,  # a conversational bot has no channel to post to
        Connection.revoked_at.is_(None),
    )
    if connection_id:
        query = query.where(Connection.id == connection_id)
    connection = await session.scalar(query.order_by(Connection.created_at).limit(1))
    if connection is None:
        raise ProblemError(404, "no_connection", f"no {provider} connection")
    if connection.status != "active":
        raise ProblemError(
            409, "connection_inactive", f"{provider} connection is {connection.status}"
        )
    return connection


BROKEN = ("invalid_token", "bot_not_allowed", "bot_not_admin")


async def mark_broken(
    rt: Runtime, connection: Connection, exc: MessengerError, product: str | None
) -> None:
    """A bot that lost its token or its rights needs a person: mark the connection and tell the
    products (``core.connection.failed``). In its own transaction, because the request that hit
    the error answers with a problem and rolls back."""
    if exc.code not in BROKEN:
        return
    async with rt.sessionmaker() as session, session.begin():
        changed = await session.scalar(
            update(Connection)
            .where(Connection.id == connection.id, Connection.status != "error")
            .values(status="error", last_error=str(exc)[:500])
            .returning(Connection.id)
        )
        if changed is None:
            return  # already marked: products heard once
        await outbox.emit(
            session,
            "core.connection.failed",
            key=connection.id,
            org_id=connection.org_id,
            data={
                "connection_id": connection.id,
                "org_id": connection.org_id,
                "provider": connection.provider,
                "kind": connection.kind,
                "reason": exc.code,
                "product": product,
            },
        )


async def _messenger_action(
    session: AsyncSession,
    rt: Runtime,
    org_id: str,
    provider: str,
    action: str,
    body: dict[str, Any],
    product: str,
) -> dict[str, Any]:
    if action == "post":
        connection = await _connection_for(session, org_id, provider, body.get("connection_id"))
        api = bot_api(rt, connection)
        url = str(body.get("url") or "") or None
        label = body.get("button_label") or Translator(
            str(body.get("locale") or rt.settings.default_locale)
        )("integrations.apply_button")
        button = (str(label), url) if url else None
        try:
            result = await api.post(
                str(connection.config["chat_id"]),
                str(body.get("text") or ""),
                username=connection.config.get("username"),
                button=button,
            )
        except MessengerError as exc:
            await mark_broken(rt, connection, exc, product)
            raise ProblemError(
                502 if not exc.permanent else 422, f"provider_{exc.code}", str(exc)
            ) from exc
        post = ExternalPost(
            id=new_id("post"),
            org_id=org_id,
            connection_id=connection.id,
            provider=provider,
            product=product,
            remote_id=result.remote_id,
            chat_id=str(connection.config["chat_id"]),
            url=result.url,
            text=str(body.get("text") or ""),
            status="published",
        )
        session.add(post)
        await session.flush()
        return {"external_ref": post.id, "url": post.url, "status": "published"}
    return await _manage_post(session, rt, org_id, action, body, product)


async def _manage_post(
    session: AsyncSession,
    rt: Runtime,
    org_id: str,
    action: str,
    body: dict[str, Any],
    product: str,
) -> dict[str, Any]:
    post = await session.get(ExternalPost, str(body.get("external_ref") or ""))
    if post is None or post.org_id != org_id or post.product != product:
        # a product changes only the postings it made, in the org it names
        raise not_found("posting")
    connection = await session.get(Connection, post.connection_id)
    if connection is None or connection.revoked_at is not None:
        raise ProblemError(409, "connection_inactive", "the channel connection was removed")
    api = bot_api(rt, connection)
    try:
        if action == "update":
            text = str(body.get("text") or post.text)
            await api.edit(post.chat_id or "", post.remote_id, text, button=None)
            post.text = text
            return {"status": post.status, "url": post.url}
        if action == "remove":
            if post.status != "removed":
                await api.delete(post.chat_id or "", post.remote_id)
                post.status = "removed"
                post.removed_at = datetime.now(UTC)
            return {"status": "removed"}
    except MessengerError as exc:
        await mark_broken(rt, connection, exc, post.product)
        if exc.code == "unsupported":
            raise ProblemError(409, "unsupported", str(exc)) from exc
        raise ProblemError(
            502 if not exc.permanent else 422, f"provider_{exc.code}", str(exc)
        ) from exc
    if action == "status":
        return {"status": post.status, "url": post.url, "stats": {}}
    raise ProblemError(404, "unknown_action", f"unknown action {action}")


async def _calendar_action(
    session: AsyncSession, rt: Runtime, org_id: str, action: str, body: dict[str, Any], product: str
) -> dict[str, Any]:
    if action == "create_event":
        event = await calendar.create_event(session, rt, org_id=org_id, product=product, body=body)
        return {"event_id": event.id, "uid": event.uid, "status": event.status}
    if action == "update_event":
        found = await session.get(CalendarEvent, str(body.get("event_id") or ""))
        if found is None or found.org_id != org_id or found.product != product:
            raise not_found("event")
        updated = await calendar.update_event(session, rt, found, body)
        return {"event_id": updated.id, "uid": updated.uid, "status": updated.status}
    if action == "cancel_event":
        await calendar.cancel_event(
            session, rt, org_id=org_id, event_id=str(body.get("event_id") or ""), product=product
        )
        return {"cancelled": True}
    raise ProblemError(404, "unknown_action", f"unknown action {action}")


async def run(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    provider: str,
    action: str,
    body: dict[str, Any],
    product: str,
) -> dict[str, Any]:
    if provider == "calendar":
        return await _calendar_action(session, rt, org_id, action, body, product)
    if provider in MESSENGERS:
        return await _messenger_action(session, rt, org_id, provider, action, body, product)
    raise ProblemError(
        404, "no_connection", f"{provider} has no API integration; use guided manual posting"
    )
