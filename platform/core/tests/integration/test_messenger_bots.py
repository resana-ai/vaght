"""Conversations through a connected bot: a product replies to the chats that wrote to its bot.

Telegram's side is what Telegram itself sends: real Update JSON posted to Core's webhook with the
secret token, delivered to the test product's process. Replies are queued as messages; one test
sends them, and answers a button press, against the live Bot API with a token Telegram revoked,
which is the only token this suite has. A bot that accepts the reply needs a real bot token and
is not verified here.
"""

import secrets
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from harness import Core, Person, authorize, new_org, service, sign_up
from sqlalchemy import select

from resana_core.crypto import seal
from resana_core.errors import ProblemError
from resana_core.kit.ids import new_id
from resana_core.models import Connection, Message, MessengerUpdate, OutboxEvent
from resana_core.services import bot_updates, comms

V1 = "/platform/v1"
HEADER = "X-Telegram-Bot-Api-Secret-Token"
PERSON = 6012345678  # a person's private chat with the bot
GROUP = -1002233445566  # a group the bot is in

PERSON_CHAT = {"id": PERSON, "first_name": "سارا", "username": "sara_jobs", "type": "private"}
SENDER = {"id": PERSON, "is_bot": False, "first_name": "سارا", "language_code": "fa"}


def message(update_id: int, chat: dict[str, Any], text: str) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 4173,
            "from": SENDER,
            "chat": chat,
            "date": 1765180800,
            "text": text,
        },
    }


def press(update_id: int, query_id: str, data: str) -> dict[str, Any]:
    """A person pressing an inline button under the bot's message, as Telegram sends it."""
    return {
        "update_id": update_id,
        "callback_query": {
            "id": query_id,
            "from": SENDER,
            "message": {
                "message_id": 4174,
                "from": {"id": 7000000001, "is_bot": True, "first_name": "Jobs bot"},
                "chat": PERSON_CHAT,
                "date": 1765180860,
                "text": "کدام شغل؟",
            },
            "chat_instance": "-5476382719123451234",
            "data": data,
        },
    }


async def _bot(core: Core, owner: Person, org: str) -> tuple[str, str]:
    """A conversational Telegram bot connection bound to the test product, as ``POST
    /connections`` with ``kind: messenger_bot`` binds it, with a token Telegram revoked."""
    connection_id = new_id("conn")
    async with core.rt.sessionmaker() as session, session.begin():
        connection = Connection(
            id=connection_id,
            org_id=org,
            provider="telegram",
            kind="messenger_bot",
            display_name="Jobs bot",
            status="active",
            config={
                "bot_id": str(7_000_000_000 + secrets.randbelow(10**9)),  # one bot per connection
                "bot_username": f"jobs_{secrets.token_hex(4)}_bot",
                "title": "Jobs",
            },
            created_by=owner.user_id,
            verified_at=datetime.now(UTC),
        )
        connection.secret_sealed = seal(
            f"{secrets.randbelow(10**9)}:revoked-{secrets.token_hex(8)}",
            purpose="connection",
            context=connection_id,
        )
        secret = bot_updates.prepare(connection, "testprod", "webhook")
        session.add(connection)
    return connection_id, secret


async def _take(core: Core, connection_id: str, secret: str, *updates: dict[str, Any]) -> None:
    """Telegram posts the updates; the worker delivers them to the test product."""
    for update in updates:
        taken = await core.http.post(
            f"/webhooks/messengers/{connection_id}", json=update, headers={HEADER: secret}
        )
        assert taken.status_code == 200, taken.text
    for _ in range(10):
        await bot_updates.dispatch_due(core.rt)
        async with core.rt.sessionmaker() as session:
            waiting = await session.scalar(
                select(MessengerUpdate.id).where(
                    MessengerUpdate.connection_id == connection_id,
                    MessengerUpdate.status != "delivered",
                )
            )
        if waiting is None:
            return
    raise AssertionError("the updates were not delivered")


async def _message(core: Core, message_id: str) -> Message:
    async with core.rt.sessionmaker() as session:
        found = await session.get(Message, message_id)
    assert found is not None
    return found


@pytest.fixture
async def product(testprod: str) -> str:
    return testprod.removesuffix("/mcp")


async def test_a_bot_replies_only_to_chats_that_wrote_to_it(core: Core, product: str) -> None:
    owner = await sign_up(core, "Bot Talker")
    org = await new_org(core, owner, "Bot Talker Co")
    connection_id, secret = await _bot(core, owner, org)
    testprod = await service(core, "testprod-api", org)
    replies = f"{V1}/connectors/{connection_id}/replies"

    async def reply(body: dict[str, Any], headers: dict[str, str] = testprod) -> httpx.Response:
        keyed = {"Idempotency-Key": secrets.token_hex(8), **headers}
        return await core.http.post(replies, json=body, headers=keyed)

    # nobody has written to the bot yet: the product writes to no one
    early = await reply({"chat_id": PERSON, "text": "سلام"})
    assert early.status_code == 403, early.text
    assert early.json()["type"].endswith("chat_not_reached")

    first = 500_000_000 + secrets.randbelow(10**8)
    query_id = str(secrets.randbelow(10**18))
    await _take(
        core,
        connection_id,
        secret,
        message(first, PERSON_CHAT, "/start job_backend"),
        press(first + 1, query_id, "apply:job_backend"),
        message(first + 2, {"id": GROUP, "title": "Backend team", "type": "supergroup"}, "hi"),
    )

    # a reply to the person, with buttons under it, answering their message
    key = {"Idempotency-Key": secrets.token_hex(8)}
    buttons = [
        [{"text": "درخواست می‌دهم", "callback_data": "apply:job_backend"}],
        [{"text": "آگهی", "url": "https://example.org/jobs/backend"}],
    ]
    sent = await reply(
        {"chat_id": PERSON, "text": "کدام شغل؟", "reply_to": 4173, "buttons": buttons},
        {**testprod, **key},
    )
    assert sent.status_code == 202, sent.text
    assert sent.json()["chat_id"] == str(PERSON)
    queued = await _message(core, sent.json()["message_id"])
    assert queued.channel == "telegram"
    assert queued.recipient == str(PERSON)
    assert queued.kind == "bot_reply"
    assert queued.product == "testprod"
    assert queued.headers[comms.INTERNAL_CONNECTION] == connection_id
    assert queued.bot_params == {
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "درخواست می‌دهم", "callback_data": "apply:job_backend"}],
                [{"text": "آگهی", "url": "https://example.org/jobs/backend"}],
            ]
        },
        "reply_to_message_id": 4173,
        "allow_sending_without_reply": True,
    }
    again = await reply(
        {"chat_id": PERSON, "text": "کدام شغل؟", "reply_to": 4173, "buttons": buttons},
        {**testprod, **key},
    )
    assert again.json()["message_id"] == sent.json()["message_id"]
    # the key names that message: without its buttons it would be another one
    other = await reply({"chat_id": PERSON, "text": "کدام شغل؟"}, {**testprod, **key})
    assert other.status_code == 422, other.text
    assert other.json()["type"].endswith("idempotency_key_reused")

    # by the update it answers, asking once for the person's phone number
    contact = [[{"text": "شماره‌ام را بفرست", "request_contact": True}], [{"text": "بعداً"}]]
    asked = await reply({"update_id": first, "text": "شماره تماس؟", "keyboard": contact})
    assert asked.status_code == 202, asked.text
    assert (await _message(core, asked.json()["message_id"])).bot_params == {
        "reply_markup": {
            "keyboard": [
                [{"text": "شماره‌ام را بفرست", "request_contact": True}],
                [{"text": "بعداً"}],
            ],
            "one_time_keyboard": True,
            "resize_keyboard": True,
        }
    }
    cleared = await reply({"chat_id": str(PERSON), "text": "ممنون", "remove_keyboard": True})
    assert cleared.status_code == 202, cleared.text
    assert (await _message(core, cleared.json()["message_id"])).bot_params == {
        "reply_markup": {"remove_keyboard": True}
    }
    # the group wrote too, but a contact button works only in a private chat
    group = await reply({"chat_id": GROUP, "text": "شماره؟", "keyboard": contact})
    assert group.status_code == 422, group.text
    assert group.json()["field"] == "keyboard"
    assert (await reply({"chat_id": GROUP, "text": "سلام گروه"})).status_code == 202

    # Telegram's limits, refused before anything is queued
    persian_64 = "ث" * 32  # 64 bytes of UTF-8
    fits = await reply(
        {"chat_id": PERSON, "text": "ok", "buttons": [[{"text": "x", "callback_data": persian_64}]]}
    )
    assert fits.status_code == 202, fits.text
    refused: list[tuple[dict[str, Any], str]] = [
        ({"buttons": [[{"text": "x", "callback_data": "a" * 65}]]}, "buttons[0][0].callback_data"),
        ({"buttons": [[{"text": "x", "callback_data": "ث" * 33}]]}, "buttons[0][0].callback_data"),
        ({"buttons": [[{"text": "x", "callback_data": ""}]]}, "buttons[0][0].callback_data"),
        (
            {"buttons": [[{"text": "x", "callback_data": "a", "url": "https://example.org"}]]},
            "buttons[0][0]",
        ),
        ({"buttons": [[{"text": "x"}]]}, "buttons[0][0]"),
        ({"buttons": [[{"text": "x", "url": "javascript:alert(1)"}]]}, "buttons[0][0].url"),
        ({"buttons": [[{"text": "", "callback_data": "a"}]]}, "buttons[0][0].text"),
        (
            {"buttons": [[{"text": str(i), "callback_data": str(i)} for i in range(9)]]},
            "buttons[0]",
        ),
        ({"buttons": [[]]}, "buttons[0]"),
        ({"buttons": [[{"text": "x", "callback_data": "a"}]], "remove_keyboard": True}, "buttons"),
    ]
    for extra, field in refused:
        bad = await reply({"chat_id": PERSON, "text": "x", **extra})
        assert bad.status_code == 422, (extra, bad.text)
        assert bad.json()["field"] == field, (extra, bad.json())
    assert (await reply({"chat_id": PERSON, "text": "x" * 4097})).status_code == 422
    both = await reply({"chat_id": PERSON, "update_id": first, "text": "x"})
    assert both.status_code == 422

    # only chats that wrote, only updates the product took
    stranger = await reply({"chat_id": 6099999999, "text": "تبلیغ"})
    assert stranger.status_code == 403
    assert stranger.json()["type"].endswith("chat_not_reached")
    unknown = await reply({"update_id": first + 99, "text": "x"})
    assert unknown.status_code == 404
    assert unknown.json()["type"].endswith("update_not_found")
    pressed = await core.http.post(
        f"{V1}/connectors/{connection_id}/callback-answers",
        json={"callback_query_id": "1234"},
        headers=testprod,
    )
    assert pressed.status_code == 404
    assert pressed.json()["type"].endswith("callback_not_found")

    # only the product the bot's updates go to, only in the bot's org
    fori = await reply({"chat_id": PERSON, "text": "x"}, await service(core, "fori-api", org))
    assert fori.status_code == 404
    other_org = await new_org(core, owner, "Bot Talker Two")
    elsewhere = await reply(
        {"chat_id": PERSON, "text": "x"}, await service(core, "testprod-api", other_org)
    )
    assert elsewhere.status_code == 404

    # nor around the rule through /messages naming the bot
    for chat, who, expect in (
        ("6099999999", testprod, 403),
        (str(PERSON), await service(core, "fori-api", org), 403),
        (str(PERSON), testprod, 202),
    ):
        through = await core.http.post(
            f"{V1}/messages",
            json={
                "channel": "telegram",
                "chat_id": chat,
                "text": "سلام",
                "connection_id": connection_id,
            },
            headers={**who, "Idempotency-Key": secrets.token_hex(8)},
        )
        assert through.status_code == expect, (chat, through.text)

    # a conversational bot has no channel to post to
    post = await core.http.post(
        f"{V1}/connectors/{connection_id}/messages",
        json={"text": "Barista wanted"},
        headers={**testprod, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert post.status_code == 409, post.text
    assert post.json()["type"].endswith("not_a_channel")

    listed = (await core.http.get(f"{V1}/connections", headers=testprod)).json()
    (bot,) = [c for c in listed["items"] if c["id"] == connection_id]
    assert bot["kind"] == "messenger_bot"
    assert bot["channels"] == []
    assert bot["updates"] == {"product": "testprod", "mode": "webhook"}


async def test_a_bot_whose_updates_another_connection_takes_is_refused(core: Core) -> None:
    owner = await sign_up(core, "Bot Twice")
    org = await new_org(core, owner, "Bot Twice Co")
    first_id, _ = await _bot(core, owner, org)
    async with core.rt.sessionmaker() as session, session.begin():
        first = await session.get(Connection, first_id)
        assert first is not None
        second = Connection(
            id=new_id("conn"),
            org_id=org,
            provider="telegram",
            kind="messenger_bot",
            display_name="Jobs bot",
            status="active",
            config={"bot_id": first.config["bot_id"], "bot_username": "renamed_jobs_bot"},
            created_by=owner.user_id,
            verified_at=datetime.now(UTC),
        )
        session.add(second)
        with pytest.raises(ProblemError, match="already takes this bot") as caught:
            await bot_updates.register(session, core.rt, second, "testprod")
    assert caught.value.status == 409
    assert caught.value.code == "bot_in_use"


@pytest.mark.network
async def test_telegram_refuses_a_revoked_bot_when_connecting_answering_and_replying(
    core: Core, product: str
) -> None:
    """The live Bot API with a token Telegram revoked: connecting the bot (``getMe``) is 422,
    answering a press is 422, and a queued reply fails with Telegram's own error. The connection
    is marked ``error`` once, and products hear it once."""
    owner = await sign_up(core, "Revoked Bot Owner")
    org = await new_org(core, owner, "Revoked Bot Co")
    revoked = f"{secrets.randbelow(10**9)}:revoked-{secrets.token_hex(8)}"

    web = await authorize(
        core,
        owner.browser,
        "testprod-web",
        "openid core.connections:write",
        redirect=f"{product}/callback",
    )
    connect = {"provider": "telegram", "bot_token": revoked, "kind": "messenger_bot"}
    refused = await core.http.post(
        f"{V1}/connections",
        json=connect,
        headers={"Authorization": f"Bearer {web}", "X-Resana-Org": org},
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["type"].endswith("connection_invalid_token")
    # a product with no bot hook has nowhere to send the bot's updates
    kadr = await authorize(core, owner.browser, "kadr-web", "openid core.connections:write")
    hookless = await core.http.post(
        f"{V1}/connections",
        json=connect,
        headers={"Authorization": f"Bearer {kadr}", "X-Resana-Org": org},
    )
    assert hookless.status_code == 422, hookless.text
    assert hookless.json()["type"].endswith("messenger_hook_required")

    connection_id, secret = await _bot(core, owner, org)
    testprod = await service(core, "testprod-api", org)
    first = 400_000_000 + secrets.randbelow(10**8)
    query_id = str(secrets.randbelow(10**18))
    await _take(
        core,
        connection_id,
        secret,
        message(first, PERSON_CHAT, "/start"),
        press(first + 1, query_id, "apply:job_backend"),
    )
    queued = await core.http.post(
        f"{V1}/connectors/{connection_id}/replies",
        json={"chat_id": PERSON, "text": "سلام سارا"},
        headers={**testprod, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert queued.status_code == 202, queued.text

    answered = await core.http.post(
        f"{V1}/connectors/{connection_id}/callback-answers",
        json={"callback_query_id": query_id, "text": "ثبت شد"},
        headers=testprod,
    )
    assert answered.status_code == 422, answered.text
    assert answered.json()["type"].endswith("provider_invalid_token")

    await comms.dispatch_due(core.rt, limit=100)
    status = await core.http.get(f"{V1}/messages/{queued.json()['message_id']}", headers=testprod)
    assert status.json()["status"] == "failed", status.text
    assert "Unauthorized" in (status.json()["error"] or "")

    async with core.rt.sessionmaker() as session:
        stored = await session.get(Connection, connection_id)
        events = (
            await session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.key.in_((connection_id, queued.json()["message_id"]))
                )
            )
        ).all()
    assert stored is not None
    assert stored.status == "error"
    kinds = [e.payload["type"] for e in events]
    assert kinds.count("core.connection.failed") == 1
    assert "core.message.failed" in kinds


async def test_a_notification_goes_through_the_bot_it_names(core: Core, product: str) -> None:
    """``connection_id`` on POST /notifications, under POST /messages' rule; without it, a product
    that converses through its own bot is not answered from another bot."""
    owner = await sign_up(core, "Notified Chat")
    org = await new_org(core, owner, f"Notified Chat {secrets.token_hex(3)}")
    connection_id, secret = await _bot(core, owner, org)
    testprod = await service(core, "testprod-api", org)

    async def notify(body: dict[str, Any], headers: dict[str, str] = testprod) -> httpx.Response:
        return await core.http.post(
            f"{V1}/notifications",
            json={"data": {"title": "مصاحبه فردا ساعت ۱۰ است"}, "channels": ["telegram"], **body},
            headers={**headers, "Idempotency-Key": secrets.token_hex(8)},
        )

    person = {"chat_id": str(PERSON), "ref": "candidate:testprod:42"}
    early = await notify({"recipient": person, "connection_id": connection_id})
    assert early.status_code == 403, early.text  # nobody has written to the bot yet
    assert early.json()["type"].endswith("chat_not_reached")

    first = 600_000_000 + secrets.randbelow(10**8)
    await _take(core, connection_id, secret, message(first, PERSON_CHAT, "/start"))

    # no connection named: the product converses through its bot here, so the notice fails
    # visibly rather than going out from another bot
    unnamed = await notify({"recipient": person})
    assert unnamed.status_code == 202, unnamed.text
    (part,) = unnamed.json()["deliveries"]
    await core.deliver_mail()
    failed = await _message(core, part["id"])
    assert (failed.status, failed.failure_reason) == ("failed", "no_connection")
    async with core.rt.sessionmaker() as session:
        found = await session.scalars(select(OutboxEvent).where(OutboxEvent.key == failed.id))
        (event,) = [e.payload["data"] for e in found if e.payload["type"] == "core.message.failed"]
    assert event["reason"] == "no_connection"
    assert event["recipient_ref"] == "candidate:testprod:42"
    assert event["notification_id"] == unnamed.json()["notification_id"]

    named = await notify({"recipient": person, "connection_id": connection_id})
    assert named.status_code == 202, named.text
    (part,) = named.json()["deliveries"]
    queued = await _message(core, part["id"])
    assert queued.headers[comms.INTERNAL_CONNECTION] == connection_id
    assert (queued.channel, queued.recipient, queued.product) == (
        "telegram",
        str(PERSON),
        "testprod",
    )

    # a chat that never wrote to the bot; another product, which does not take its updates
    for body, headers in (
        ({"recipient": {"chat_id": str(GROUP)}, "connection_id": connection_id}, testprod),
        (
            {"recipient": person, "connection_id": connection_id},
            await service(core, "pazira-api", org),
        ),
    ):
        refused = await notify(body, headers)
        assert refused.status_code == 403, refused.text
        assert refused.json()["type"].endswith("chat_not_reached")

    # another org's connection is not found; a Telegram bot is not a Bale one
    elsewhere = await new_org(core, owner, f"Other Chat {secrets.token_hex(3)}")
    missing = await notify(
        {"recipient": person, "connection_id": connection_id},
        await service(core, "testprod-api", elsewhere),
    )
    assert missing.status_code == 404, missing.text
    wrong = await notify(
        {"recipient": person, "connection_id": connection_id, "channels": ["bale"]}
    )
    assert wrong.status_code == 422, wrong.text
