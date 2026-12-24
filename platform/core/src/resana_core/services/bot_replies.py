"""Conversations through a connected bot: a product replies to the chats that wrote to its bot.

A product that takes a bot's updates (``bot_updates``) answers through the same connection:

- ``reply`` queues a message to one chat, by ``chat_id`` or by the ``update_id`` the product took,
  with an inline keyboard (callback and URL buttons), a one-time reply keyboard (a
  ``request_contact`` button) or the removal of one. The message goes out through the messages
  worker with its retries; ``GET /messages/{id}`` tells how it went.
- ``answer`` answers a pressed button (``answerCallbackQuery``), at once.

Both are scoped: only the product the connection hands its updates to, only through that
connection, only to a chat whose update Core delivered to that product (``messenger_chats``) and
only for a button press Core delivered to it. A product cannot message arbitrary chats.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.errors import ProblemError, invalid, not_found
from resana_core.models import Connection, Message, MessengerChat, MessengerUpdate
from resana_core.providers.messengers import (
    REMOVE_KEYBOARD,
    MarkupError,
    MessengerError,
    asks_contact,
    inline_keyboard,
    reply_keyboard,
)
from resana_core.runtime import Runtime
from resana_core.services import bot_updates, comms, connectors


async def bot_for(
    session: AsyncSession, *, connection_id: str, org_id: str, product: str
) -> Connection:
    """The org's live bot connection whose updates go to ``product``; 404 for any other."""
    connection = await session.get(Connection, connection_id)
    taker = (connection.config.get("updates") or {}).get("product") if connection else None
    if (
        connection is None
        or connection.org_id != org_id
        or connection.revoked_at is not None
        or connection.provider not in bot_updates.PROVIDERS
        or taker != product
    ):
        raise not_found("connection")
    if connection.status != "active":
        raise ProblemError(409, "connection_inactive", f"the connection is {connection.status}")
    return connection


async def sending_connection(
    session: AsyncSession,
    connection_id: str,
    *,
    org_id: str | None,
    product: str,
    channel: str,
    chat: str,
    field: str = "channel",
) -> Connection:
    """The org's bot connection a product names to send ``chat`` a message through (404 for any
    other org's). Through it a product writes only to the bot's own channel or, when it takes the
    bot's updates, to a chat whose update Core delivered to it; else 403 ``chat_not_reached``."""
    connection = await session.get(Connection, connection_id)
    if (
        connection is None
        or org_id is None
        or connection.org_id != org_id
        or connection.revoked_at is not None
    ):
        raise not_found("connection")
    if connection.provider != channel:
        raise invalid(f"the connection is a {connection.provider} bot", field=field)
    username = connection.config.get("username")
    own = {str(connection.config.get("chat_id") or ""), f"@{username}" if username else ""}
    own.discard("")
    taker = (connection.config.get("updates") or {}).get("product")
    if chat not in own and not (taker == product and await reached(session, connection.id, chat)):
        raise ProblemError(
            403,
            "chat_not_reached",
            "through a connected bot a product writes only to its channel or to chats whose "
            "updates it took",
        )
    return connection


async def reached(session: AsyncSession, connection_id: str, chat_id: str) -> bool:
    """Whether a chat's update reached the connection's product (so it may be written to)."""
    return await session.get(MessengerChat, (connection_id, chat_id.strip())) is not None


async def chat(
    session: AsyncSession, connection: Connection, *, chat_id: str | None, update_id: int | None
) -> MessengerChat:
    """The chat a reply goes to: named, or the one an update the product took came from."""
    if (chat_id is None) == (update_id is None):
        raise invalid("name the chat with chat_id or update_id, not both", field="chat_id")
    if update_id is not None:
        found = await session.scalar(
            select(MessengerUpdate.chat_id).where(
                MessengerUpdate.connection_id == connection.id,
                MessengerUpdate.update_id == update_id,
                MessengerUpdate.status == "delivered",
            )
        )
        if not found:
            raise ProblemError(
                404,
                "update_not_found",
                "no update with this update_id and a chat reached the product through this "
                "connection",
            )
        chat_id = found
    seen = await session.get(MessengerChat, (connection.id, str(chat_id).strip()))
    if seen is None:
        raise ProblemError(
            403,
            "chat_not_reached",
            "a product replies only to chats whose updates it took through this connection",
        )
    return seen


def params(
    to: MessengerChat,
    *,
    buttons: list[list[dict[str, Any]]] | None,
    keyboard: list[list[dict[str, Any]]] | None,
    remove_keyboard: bool,
    reply_to: int | None,
) -> dict[str, Any]:
    """The reply's own sendMessage parameters, checked against Telegram's limits now (a refused
    keyboard is a 422 here, not a failed message later)."""
    if sum((buttons is not None, keyboard is not None, remove_keyboard)) > 1:
        raise invalid("send one of buttons, keyboard or remove_keyboard", field="buttons")
    out: dict[str, Any] = {}
    try:
        if buttons is not None:
            out["reply_markup"] = inline_keyboard(buttons)
        elif keyboard is not None:
            out["reply_markup"] = reply_keyboard(keyboard)
            if asks_contact(out["reply_markup"]) and to.chat_type != "private":
                raise invalid(
                    "a request_contact button works in private chats only", field="keyboard"
                )
        elif remove_keyboard:
            out["reply_markup"] = dict(REMOVE_KEYBOARD)
    except MarkupError as exc:
        raise invalid(str(exc), field=exc.field) from exc
    if reply_to is not None:
        out["reply_to_message_id"] = reply_to
        out["allow_sending_without_reply"] = True  # the person may have deleted it
    return out


async def reply(
    session: AsyncSession,
    rt: Runtime,
    *,
    connection: Connection,
    product: str,
    to: MessengerChat,
    text: str,
    bot_params: dict[str, Any],
    idempotency_key: str | None,
) -> Message:
    """Queue the reply; the messages worker sends it through the connection's bot."""
    return await comms.enqueue(
        session,
        product=product,
        channel=connection.provider,
        to=to.chat_id,
        body=text,
        org_id=connection.org_id,
        locale=rt.settings.default_locale,
        idempotency_key=(
            f"{product}:bot-reply:{connection.id}:{idempotency_key}" if idempotency_key else None
        ),
        kind="bot_reply",
        connection_id=connection.id,
        bot_params=bot_params,
    )


async def answer(
    session: AsyncSession,
    rt: Runtime,
    connection: Connection,
    *,
    product: str,
    callback_query_id: str,
    text: str | None,
    show_alert: bool,
    cache_time: int,
) -> None:
    """Answer a button press the product took through this connection."""
    pressed = await session.scalar(
        select(MessengerUpdate.id)
        .where(
            MessengerUpdate.connection_id == connection.id,
            MessengerUpdate.callback_query_id == callback_query_id,
            MessengerUpdate.status == "delivered",
        )
        .limit(1)
    )
    if pressed is None:
        raise ProblemError(
            404,
            "callback_not_found",
            "no button press with this callback_query_id reached the product through this "
            "connection",
        )
    try:
        await bot_updates.bot(rt, connection).answer_callback(
            callback_query_id, text=text, show_alert=show_alert, cache_time=cache_time
        )
    except MessengerError as exc:
        if exc.code == "invalid_token":
            await connectors.mark_broken(rt, connection, exc, product)
        raise ProblemError(422 if exc.permanent else 502, f"provider_{exc.code}", str(exc)) from exc
