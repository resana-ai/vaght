"""A ping to a product's bot hook, like GitHub's ping webhook: a product checks its hook against
Core itself.

The hook is the test product's own process, which verifies Core's JWT against Core's JWKS (issuer,
``aud`` testprod, hook token type, purpose, body digest) exactly as it does for a bot update. The
ping is asked for through Core's real API, by the product's service token or by an org owner
through the product's web client, and the worker's own delivery loop posts it.
"""

import secrets
from typing import Any

import httpx
import pytest
from harness import Core, Person, accept_invitation, authorize, new_org, service, sign_up
from sqlalchemy import select

from resana_core.models import AuditEvent, MessengerUpdate, OutboxEvent
from resana_core.services import bot_updates

V1 = "/platform/v1"
PING = f"{V1}/messenger/hook/ping"


@pytest.fixture
async def product(testprod: str) -> str:
    """The test product's base URL (its process is up once ``testprod`` is)."""
    return testprod.removesuffix("/mcp")


async def _received(product: str, delivery_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(base_url=product) as http:
        listed = (await http.get("/messenger/updates")).json()["updates"]
    return [u for u in listed if u["delivery"].get("id") == delivery_id]


async def _status(core: Core, ping_id: str, headers: dict[str, str]) -> dict[str, Any]:
    response = await core.http.get(f"{V1}/messenger/hook/pings/{ping_id}", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _member(core: Core, owner: Person, org: str, role: str) -> Person:
    person = await sign_up(core, f"Ping {role}")
    invited = await core.http.post(
        f"{V1}/orgs/{org}/invitations",
        json={"email": person.email, "role": role},
        headers=owner.auth(org),
    )
    assert invited.status_code == 201, invited.text
    await accept_invitation(core, person)
    person.org_id = org
    return person


async def test_a_ping_reaches_the_hook_signed_as_an_update_is(core: Core, product: str) -> None:
    owner = await sign_up(core, "Ping Owner")
    org = await new_org(core, owner, f"Ping {secrets.token_hex(3)}")
    testprod = await service(core, "testprod-api", org)

    # whatever the caller sends, the ping carries only what Core writes: no update gets in
    asked = await core.http.post(
        PING,
        json={
            "type": "update",
            "connection_id": "conn_forged",
            "update_id": 1,
            "update": {"update_id": 1, "message": {"chat": {"id": 1}, "text": "/start"}},
        },
        headers=testprod,
    )
    assert asked.status_code == 202, asked.text
    ping = asked.json()
    assert ping["product"] == "testprod"
    assert ping["org_id"] == org
    assert ping["status"] == "pending"

    await bot_updates.dispatch_due(core.rt)
    done = await _status(core, ping["id"], testprod)
    assert done["status"] == "delivered", done
    assert done["attempts"] == 1
    assert done["response_status"] == 200
    assert done["delivered_at"] is not None

    (got,) = await _received(product, ping["id"])
    assert got["delivery"] == {
        "type": "ping",
        "id": ping["id"],
        "org_id": org,
        "product": "testprod",
    }
    claims = got["claims"]
    assert claims["aud"] == "testprod"
    assert claims["iss"] == core.base_url
    assert claims["purpose"] == "messenger.update"
    assert claims["type"] == "ping"
    assert claims["delivery_id"] == ping["id"]
    assert "update_id" not in claims
    assert "connection_id" not in claims
    assert got["event_header"] == "ping"
    assert got["update_id_header"] is None
    assert got["delivery_header"] == ping["id"]

    # the hook token is for that body only
    async with httpx.AsyncClient(base_url=product) as http:
        forged = await http.post(
            "/messenger/updates",
            json={**got["delivery"], "update": {"update_id": 1}},
            headers={"Authorization": got["authorization"]},
        )
    assert forged.status_code == 401

    # it is audited, and announces nothing
    async with core.rt.sessionmaker() as session:
        (entry,) = (
            await session.scalars(select(AuditEvent).where(AuditEvent.subject == ping["id"]))
        ).all()
        assert entry.org_id == org
        assert entry.action == "messenger.hook_pinged"
        assert entry.actor["type"] == "service"
        assert entry.meta == {"product": "testprod"}
        events = (
            await session.scalars(select(OutboxEvent).where(OutboxEvent.key == ping["id"]))
        ).all()
        assert events == []

    # the ping is the product's own, in its org
    for headers in (
        await service(core, "fori-api", org),
        await service(core, "testprod-api", await new_org(core, owner, "Ping elsewhere")),
        (await sign_up(core, "Ping Stranger")).auth(org),
    ):
        hidden = await core.http.get(f"{V1}/messenger/hook/pings/{ping['id']}", headers=headers)
        assert hidden.status_code == 404, hidden.text


async def test_a_failed_ping_is_not_retried_and_pings_are_limited(core: Core, product: str) -> None:
    owner = await sign_up(core, "Ping Limits")
    org = await new_org(core, owner, f"Ping {secrets.token_hex(3)}")
    testprod = await service(core, "testprod-api", org)

    await bot_updates.dispatch_due(core.rt)  # nothing else due takes the outage below
    async with httpx.AsyncClient(base_url=product) as http:
        await http.post("/messenger/outage", json={"failures": 1})
    asked = await core.http.post(PING, headers=testprod)
    assert asked.status_code == 202, asked.text
    ping_id = asked.json()["id"]
    await bot_updates.dispatch_due(core.rt)
    failed = await _status(core, ping_id, testprod)
    assert failed["status"] == "dead", failed
    assert failed["attempts"] == 1
    assert failed["response_status"] == 503
    assert failed["error"] == "HTTP 503"
    await bot_updates.dispatch_due(core.rt)
    assert (await _status(core, ping_id, testprod))["attempts"] == 1
    assert await _received(product, ping_id) == []
    async with core.rt.sessionmaker() as session:
        row = await session.get(MessengerUpdate, ping_id)
        assert row is not None
        assert row.next_attempt_at is None
        dead = (await session.scalars(select(OutboxEvent).where(OutboxEvent.key == ping_id))).all()
        assert dead == []

    # at most ``limit`` a minute (a minute's window may turn over mid-test: two windows at most)
    limit = core.rt.settings.messenger_ping_per_minute
    accepted = 1
    for _ in range(2 * limit):
        refused = await core.http.post(PING, headers=testprod)
        if refused.status_code != 202:
            break
        accepted += 1
    assert refused.status_code == 429, refused.text
    assert limit <= accepted <= 2 * limit
    assert refused.json()["type"].endswith("rate_limited")
    assert refused.json()["retry_after"] > 0
    # the limit is the org's and the product's: another org pings its own hook
    elsewhere = await service(core, "testprod-api", await new_org(core, owner, "Ping elsewhere"))
    assert (await core.http.post(PING, headers=elsewhere)).status_code == 202
    await bot_updates.dispatch_due(core.rt)


async def test_an_owner_pings_an_installed_product_and_members_cannot(
    core: Core, product: str
) -> None:
    owner = await sign_up(core, "Ping Admin")
    org = await new_org(core, owner, f"Ping {secrets.token_hex(3)}")
    web = await authorize(
        core,
        owner.browser,
        "testprod-web",
        "openid core.connections:read core.connections:write",
        redirect=f"{product}/callback",
    )
    person = {"Authorization": f"Bearer {web}", "X-Resana-Org": org}

    asked = await core.http.post(PING, json={"product": "testprod"}, headers=person)
    assert asked.status_code == 202, asked.text
    ping_id = asked.json()["id"]
    await bot_updates.dispatch_due(core.rt)
    assert (await _status(core, ping_id, person))["status"] == "delivered"
    (got,) = await _received(product, ping_id)
    assert got["delivery"]["type"] == "ping"
    async with core.rt.sessionmaker() as session:
        entry = await session.scalar(select(AuditEvent).where(AuditEvent.subject == ping_id))
        assert entry is not None
        assert entry.actor == {"type": "user", "id": owner.user_id}

    # a product with no bot hook has nothing to ping
    hookless = await core.http.post(PING, json={"product": "kadr"}, headers=person)
    assert hookless.status_code == 409, hookless.text
    assert hookless.json()["type"].endswith("no_hook")
    unknown = await core.http.post(PING, json={"product": "nosuch"}, headers=person)
    assert unknown.status_code == 404, unknown.text

    # a product pings only its own hook
    other = await core.http.post(
        PING, json={"product": "testprod"}, headers=await service(core, "fori-api", org)
    )
    assert other.status_code == 403, other.text

    # owners and admins only
    recruiter = await _member(core, owner, org, "recruiter")
    member_web = await authorize(
        core,
        recruiter.browser,
        "testprod-web",
        "openid core.connections:read core.connections:write",
        redirect=f"{product}/callback",
    )
    member = {"Authorization": f"Bearer {member_web}", "X-Resana-Org": org}
    refused = await core.http.post(PING, json={"product": "testprod"}, headers=member)
    assert refused.status_code == 403, refused.text
    hidden = await core.http.get(f"{V1}/messenger/hook/pings/{ping_id}", headers=member)
    assert hidden.status_code == 403, hidden.text

    # a product the org has not installed is not pinged in its name
    bare_owner = await sign_up(core, "Ping Bare")
    bare = await new_org(core, bare_owner, f"Ping bare {secrets.token_hex(3)}", install=False)
    bare_web = await authorize(
        core,
        bare_owner.browser,
        "testprod-web",
        "openid core.connections:read core.connections:write",
        redirect=f"{product}/callback",
    )
    absent = await core.http.post(
        PING,
        json={"product": "testprod"},
        headers={"Authorization": f"Bearer {bare_web}", "X-Resana-Org": bare},
    )
    assert absent.status_code == 404, absent.text
