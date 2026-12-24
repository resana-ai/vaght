"""Bot updates reach the product that connected the bot, once.

Telegram's side is what Telegram itself sends: a real Update JSON (a /start command a person typed
to the bot) posted to Core's real webhook endpoint with the ``X-Telegram-Bot-Api-Secret-Token``
header, the way the SMS carrier's callbacks are tested. The product is the test product's own
process, which takes the update on its manifest's ``messenger.hook_url`` after verifying Core's
JWT against Core's JWKS (issuer, ``aud`` testprod, hook token type, purpose, body digest).

``setWebhook``, ``deleteWebhook`` and ``getUpdates`` against the live Telegram and Bale APIs need a
real bot token and are not verified here; the connection is bound to its product with the same
step ``POST /connections`` takes (``bot_updates.prepare``), and only Telegram's refusal of a
revoked token is exercised against the live API.
"""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from harness import Core, Person, new_org, sign_up
from sqlalchemy import select, update

from resana_core.crypto import seal
from resana_core.errors import ProblemError
from resana_core.kit.ids import new_id
from resana_core.models import Connection, MessengerUpdate, OutboxEvent
from resana_core.services import bot_updates
from resana_core.services.webhooks import BACKOFF

HEADER = "X-Telegram-Bot-Api-Secret-Token"


def telegram_update(update_id: int, text: str) -> dict[str, Any]:
    """A message update as Telegram's Bot API sends it to a webhook."""
    return {
        "update_id": update_id,
        "message": {
            "message_id": 4173,
            "from": {
                "id": 6012345678,
                "is_bot": False,
                "first_name": "سارا",
                "last_name": "احمدی",
                "username": "sara_ahmadi_jobs",
                "language_code": "fa",
            },
            "chat": {
                "id": 6012345678,
                "first_name": "سارا",
                "last_name": "احمدی",
                "username": "sara_ahmadi_jobs",
                "type": "private",
            },
            "date": 1765180800,
            "text": text,
            "entities": [{"offset": 0, "length": 6, "type": "bot_command"}],
        },
    }


async def _bot(
    core: Core, owner: Person, org: str, *, product: str, mode: bot_updates.Mode
) -> tuple[str, str]:
    """A Telegram bot connection whose token Telegram has since revoked (none of these tests
    holds a live one), bound to ``product`` as ``POST /connections`` binds it."""
    connection_id = new_id("conn")
    async with core.rt.sessionmaker() as session, session.begin():
        connection = Connection(
            id=connection_id,
            org_id=org,
            provider="telegram",
            kind="messenger_channel",
            display_name="Jobs bot",
            status="active",
            config={
                "chat_id": "@resana_jobs_test",
                "title": "Jobs",
                "bot_username": f"jobs_{secrets.token_hex(4)}_bot",  # one bot per connection
            },
            created_by=owner.user_id,
            verified_at=datetime.now(UTC),
        )
        connection.secret_sealed = seal(
            f"{secrets.randbelow(10**9)}:revoked-{secrets.token_hex(8)}",
            purpose="connection",
            context=connection_id,
        )
        secret = bot_updates.prepare(connection, product, mode)
        session.add(connection)
    return connection_id, secret


async def _deliver(core: Core, delivery_id: str) -> MessengerUpdate:
    """Run the worker's delivery loop until this update is no longer due."""
    for _ in range(20):
        await bot_updates.dispatch_due(core.rt)
        async with core.rt.sessionmaker() as session:
            row = await session.get(MessengerUpdate, delivery_id)
        assert row is not None
        if row.status not in ("pending",) and (
            row.next_attempt_at is None or row.next_attempt_at > datetime.now(UTC)
        ):
            return row
    raise AssertionError(f"{delivery_id} was not attempted")


async def _rows(core: Core, connection_id: str) -> list[MessengerUpdate]:
    async with core.rt.sessionmaker() as session:
        found = await session.scalars(
            select(MessengerUpdate)
            .where(MessengerUpdate.connection_id == connection_id)
            .order_by(MessengerUpdate.update_id)
        )
        return list(found.all())


async def _events(core: Core, connection_id: str, kind: str) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        found = await session.scalars(
            select(OutboxEvent).where(OutboxEvent.key == connection_id).order_by(OutboxEvent.id)
        )
        return [e.payload["data"] for e in found.all() if e.payload["type"] == kind]


async def _received(product: str, connection_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(base_url=product) as http:
        listed = (await http.get("/messenger/updates")).json()["updates"]
    return [u for u in listed if u["delivery"].get("connection_id") == connection_id]


@pytest.fixture
async def product(testprod: str) -> str:
    """The test product's base URL (its process is up once ``testprod`` is)."""
    return testprod.removesuffix("/mcp")


async def test_a_telegram_update_reaches_the_product_once(core: Core, product: str) -> None:
    owner = await sign_up(core, "Bot Owner")
    org = await new_org(core, owner, "Bot Owner Co")
    connection_id, secret = await _bot(core, owner, org, product="testprod", mode="webhook")
    update_id = 800_000_000 + secrets.randbelow(10**8)
    sent = telegram_update(update_id, "/start job_backend")
    path = f"/webhooks/messengers/{connection_id}"

    # only the secret Core gave Telegram opens the endpoint
    for headers in ({HEADER: "wrong-" + secret[6:]}, {}):
        refused = await core.http.post(path, json=sent, headers=headers)
        assert refused.status_code == 401, refused.text
        assert refused.json()["type"].endswith("invalid_secret_token")
    unknown = await core.http.post(
        f"/webhooks/messengers/{new_id('conn')}", json=sent, headers={HEADER: secret}
    )
    assert unknown.status_code == 401
    assert await _rows(core, connection_id) == []

    taken = await core.http.post(path, json=sent, headers={HEADER: secret})
    assert taken.status_code == 200, taken.text
    assert taken.json() == {"ok": True, "duplicate": False}
    # Telegram resends what it thinks was not answered: taken once
    again = await core.http.post(path, json=sent, headers={HEADER: secret})
    assert again.json() == {"ok": True, "duplicate": True}
    (row,) = await _rows(core, connection_id)
    assert row.update_id == update_id
    assert row.product == "testprod"
    assert row.payload == sent

    delivered = await _deliver(core, row.id)
    assert delivered.status == "delivered", delivered.error
    assert delivered.attempts == 1
    assert delivered.payload == {}  # Core keeps no copy of what the product took

    (got,) = await _received(product, connection_id)
    assert got["delivery"] == {
        "type": "update",
        "id": row.id,
        "connection_id": connection_id,
        "org_id": org,
        "provider": "telegram",
        "update_id": update_id,
        "update": sent,
    }
    claims = got["claims"]
    assert claims["aud"] == "testprod"
    assert claims["iss"] == core.base_url
    assert claims["sub"] == "resana-core"
    assert claims["token_type"] == "messenger_update"
    assert claims["update_id"] == update_id
    assert claims["type"] == "update"
    assert claims["exp"] - claims["iat"] == core.rt.settings.messenger_hook_token_ttl
    assert got["update_id_header"] == str(update_id)
    assert got["delivery_header"] == row.id
    assert got["event_header"] == "update"

    # a replay after delivery is not stored or delivered again
    replay = await core.http.post(path, json=sent, headers={HEADER: secret})
    assert replay.json() == {"ok": True, "duplicate": True}
    await bot_updates.dispatch_due(core.rt)
    assert len(await _received(product, connection_id)) == 1
    assert len(await _rows(core, connection_id)) == 1

    # the event carries references, not what the person wrote
    (received,) = await _events(core, connection_id, "core.messenger.update_received")
    assert received == {
        "delivery_id": row.id,
        "connection_id": connection_id,
        "provider": "telegram",
        "product": "testprod",
        "update_id": update_id,
    }

    # a body that is not an update is refused
    bad = await core.http.post(path, json={"message": {}}, headers={HEADER: secret})
    assert bad.status_code == 422
    # the delivery's token says it is a hook token: the product's API does not take it
    async with httpx.AsyncClient(base_url=product) as http:
        mcp = await http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Authorization": got["authorization"]},
        )
        assert mcp.status_code == 401
        # nor does the hook take the same token for another body
        other = await http.post(
            "/messenger/updates",
            json={**got["delivery"], "update": telegram_update(update_id, "/stop")},
            headers={"Authorization": got["authorization"]},
        )
        assert other.status_code == 401
    assert len(await _received(product, connection_id)) == 1

    # once the connection is revoked its secret opens nothing
    async with core.rt.sessionmaker() as session, session.begin():
        await session.execute(
            update(Connection)
            .where(Connection.id == connection_id)
            .values(status="revoked", revoked_at=datetime.now(UTC))
        )
    gone = await core.http.post(
        path, json=telegram_update(update_id + 1, "/help"), headers={HEADER: secret}
    )
    assert gone.status_code == 401


async def test_a_product_that_is_down_gets_the_update_later_or_it_is_dead_lettered(
    core: Core, product: str
) -> None:
    owner = await sign_up(core, "Retry Owner")
    org = await new_org(core, owner, "Retry Owner Co")
    connection_id, secret = await _bot(core, owner, org, product="testprod", mode="webhook")
    path = f"/webhooks/messengers/{connection_id}"
    first = 700_000_000 + secrets.randbelow(10**8)
    second = first + 1

    async with httpx.AsyncClient(base_url=product) as http:
        await http.post("/messenger/outage", json={"failures": 1})
    sent = telegram_update(first, "/start job_support")
    assert (await core.http.post(path, json=sent, headers={HEADER: secret})).status_code == 200
    (row,) = await _rows(core, connection_id)
    failed = await _deliver(core, row.id)
    assert failed.status == "retrying"
    assert failed.attempts == 1
    assert failed.error == "HTTP 503"
    assert failed.next_attempt_at is not None
    assert failed.next_attempt_at > datetime.now(UTC) + timedelta(seconds=BACKOFF[0] - 10)
    assert await _received(product, connection_id) == []

    # the backoff passes, as time would
    async with core.rt.sessionmaker() as session, session.begin():
        await session.execute(
            update(MessengerUpdate)
            .where(MessengerUpdate.id == row.id)
            .values(next_attempt_at=datetime.now(UTC))
        )
    retried = await _deliver(core, row.id)
    assert retried.status == "delivered"
    assert retried.attempts == 2
    assert [u["delivery"]["update_id"] for u in await _received(product, connection_id)] == [first]

    # an update the product never takes is dead-lettered after the last attempt
    late = telegram_update(second, "/start job_backend")
    assert (await core.http.post(path, json=late, headers={HEADER: secret})).status_code == 200
    rows = await _rows(core, connection_id)
    dead_id = rows[-1].id
    async with core.rt.sessionmaker() as session, session.begin():
        await session.execute(
            update(MessengerUpdate)
            .where(MessengerUpdate.id == dead_id)
            .values(attempts=len(BACKOFF), status="retrying")
        )
    async with httpx.AsyncClient(base_url=product) as http:
        await http.post("/messenger/outage", json={"failures": 1})
    dead = await _deliver(core, dead_id)
    assert dead.status == "dead"
    assert dead.attempts == len(BACKOFF) + 1
    assert dead.payload == late  # kept for inspection until CORE_MESSENGER_UPDATE_RETENTION_DAYS
    (lettered,) = await _events(core, connection_id, "core.messenger.update_dead_lettered")
    assert lettered == {
        "delivery_id": dead_id,
        "connection_id": connection_id,
        "provider": "telegram",
        "product": "testprod",
        "update_id": second,
        "attempts": len(BACKOFF) + 1,
        "reason": "delivery_failed",
    }
    assert [u["delivery"]["update_id"] for u in await _received(product, connection_id)] == [first]


async def test_updates_for_an_uninstalled_product_are_dead_lettered(
    core: Core, product: str
) -> None:
    owner = await sign_up(core, "Uninstall Owner")
    org = await new_org(core, owner, "Uninstall Owner Co")
    connection_id, secret = await _bot(core, owner, org, product="testprod", mode="webhook")
    removed = await core.http.delete(
        f"/platform/v1/orgs/{org}/products/testprod", headers=owner.auth()
    )
    assert removed.status_code == 204, removed.text
    update_id = 600_000_000 + secrets.randbelow(10**8)
    posted = await core.http.post(
        f"/webhooks/messengers/{connection_id}",
        json=telegram_update(update_id, "/start"),
        headers={HEADER: secret},
    )
    assert posted.status_code == 200
    (row,) = await _rows(core, connection_id)
    dead = await _deliver(core, row.id)
    assert dead.status == "dead"
    assert dead.attempts == 0
    (lettered,) = await _events(core, connection_id, "core.messenger.update_dead_lettered")
    assert lettered["reason"] == "product_not_installed"
    assert await _received(product, connection_id) == []


@pytest.mark.network
async def test_telegram_refusing_a_revoked_token_stops_polling_and_tells_products(
    core: Core,
) -> None:
    """The live Bot API: ``deleteWebhook`` (how a polling bot is registered) and ``getUpdates``
    with a token Telegram revoked. Registering fails with 422; polling marks the connection
    ``error`` and sends ``core.connection.failed`` naming the product."""
    owner = await sign_up(core, "Poll Owner")
    org = await new_org(core, owner, "Poll Owner Co")
    connection_id, _ = await _bot(core, owner, org, product="testprod", mode="poll")
    assert bot_updates.mode(core.rt.settings, "telegram") == "poll"  # no https public URL here

    async with core.rt.sessionmaker() as session, session.begin():
        connection = await session.get(Connection, connection_id)
        assert connection is not None
        with pytest.raises(ProblemError) as refused:
            await bot_updates.register(session, core.rt, connection, "testprod")
    assert refused.value.status == 422
    assert refused.value.code == "connection_invalid_token"

    await bot_updates.poll(core.rt)
    async with core.rt.sessionmaker() as session:
        stored = await session.get(Connection, connection_id)
    assert stored is not None
    assert stored.status == "error"
    (failed,) = await _events(core, connection_id, "core.connection.failed")
    assert failed["reason"] == "invalid_token"
    assert failed["product"] == "testprod"
