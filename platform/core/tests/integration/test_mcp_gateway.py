"""Core's MCP gateway the way an MCP client meets it: discovery of the protected resource, dynamic
client registration, the authorization-code flow through Core's real sign-in and consent page, then
tools listed and called with the official MCP client. Product tools are served by the test product,
a separate MCP server process that verifies Core's exchanged tokens against Core's JWKS."""

import html
import re
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from harness import Core, Person, free_port, new_org, sign_up
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)
from mcp.types import CallToolResult

pytestmark = pytest.mark.integration

V1 = "/platform/v1"


class Storage:
    """Where an MCP client keeps its registration and tokens (in memory, for one test)."""

    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


class Browser:
    """The person's signed-in browser: opens the authorization URL, allows on the consent page and
    reads the code from the redirect to the client's loopback address."""

    def __init__(self, person: Person) -> None:
        self.person = person
        self.result: AuthorizationCodeResult | None = None
        self.consented = False

    async def open(self, url: str) -> None:
        page = await self.person.browser.get(url)
        if page.status_code == 200:
            csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)
            query = re.search(r'name="query" value="([^"]+)"', page.text)
            assert csrf, page.text[:500]
            assert query, page.text[:500]
            page = await self.person.browser.post(
                "/oauth/consent",
                data={
                    "csrf": csrf.group(1),
                    "query": html.unescape(query.group(1)),
                    "decision": "allow",
                },
            )
            self.consented = True
        assert page.status_code in (302, 303), page.text[:500]
        params = parse_qs(urlparse(page.headers["location"]).query)
        self.result = AuthorizationCodeResult(
            code=params["code"][0], state=params["state"][0], iss=params.get("iss", [None])[0]
        )

    async def callback(self) -> AuthorizationCodeResult:
        assert self.result is not None
        return self.result


def mcp_client(core: Core, person: Person, storage: Storage, browser: Browser) -> Client:
    provider = OAuthClientProvider(
        server_url=f"{core.base_url}/mcp",
        client_metadata=OAuthClientMetadata(
            client_name="Desk assistant",
            redirect_uris=[f"http://127.0.0.1:{free_port()}/callback"],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
            scope="openid profile",
        ),
        storage=storage,
        redirect_handler=browser.open,
        callback_handler=browser.callback,
    )
    http = httpx2.AsyncClient(auth=provider, timeout=httpx2.Timeout(60))
    return Client(streamable_http_client(f"{core.base_url}/mcp", http_client=http), cache=None)


def body(result: CallToolResult) -> Any:
    assert result.structured_content is not None, result
    return result.structured_content


async def test_mcp_advertises_core_as_its_authorization_server(core: Core) -> None:
    resource = await core.http.get("/.well-known/oauth-protected-resource/mcp")
    assert resource.status_code == 200
    assert resource.json()["resource"] == f"{core.base_url}/mcp"
    assert resource.json()["authorization_servers"] == [core.base_url]
    assert (await core.http.get("/.well-known/oauth-protected-resource")).json() == resource.json()

    hello = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    plain = await core.http.post(
        "/mcp", json=hello, headers={"Accept": "application/json, text/event-stream"}
    )
    assert plain.status_code == 401
    challenge = plain.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{core.base_url}/.well-known/oauth-protected-resource/mcp"' in (
        challenge
    )

    # a token Core issued for another audience is refused
    person = await sign_up(core, "Audience Check")
    await new_org(core, person, "Audience Co")
    other = await core.http.post(
        "/mcp",
        json=hello,
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {person.token}",
        },
    )
    assert other.status_code == 401
    assert 'error="invalid_token"' in other.headers["www-authenticate"]


async def test_mcp_client_registers_signs_in_and_uses_core_and_product_tools(
    core: Core, testprod: str
) -> None:
    owner = await sign_up(core, "Mcp Owner")
    org = await new_org(core, owner, f"Mcp {secrets.token_hex(3)}")
    storage = Storage()
    browser = Browser(owner)

    async with mcp_client(core, owner, storage, browser) as client:
        listed = await client.list_tools()
        names = {t.name for t in listed.tools}
        assert {"core.whoami", "core.search_jobs", "core.remember", "core.recall"} <= names
        assert {"testprod.list_jobs", "testprod.send_offer", "testprod.list_offers"} <= names
        offer_tool = next(t for t in listed.tools if t.name == "testprod.send_offer")
        assert offer_tool.annotations is not None
        assert offer_tool.annotations.open_world_hint is True
        assert "[class: outward]" in (offer_tool.description or "")

        me = body(await client.call_tool("core.whoami", {}))
        assert me["user_id"] == owner.user_id
        assert me["org_id"] == org
        assert me["role"] == "owner"
        agent = me["agent"]
        assert agent.startswith("agt_")

        # the product sees an exchanged token: for it alone, for the person, acted by Core
        jobs = body(await client.call_tool("testprod.list_jobs", {}))
        token = jobs["token"]
        assert token["aud"] == ["testprod"]
        assert token["sub"] == owner.user_id
        assert token["org_id"] == org
        assert token["token_type"] == "exchanged"
        assert token["act"]["sub"] == "resana-core"
        assert token["act"]["agent"] == agent
        assert token["agent_id"] == agent
        assert set(token["scope"].split()) == {"testprod.jobs:read", "testprod.offers:send"}

        # outward: a person approves first, then the same call runs exactly once
        offer = {"job_id": "job_backend", "candidate": "Sara Ahmadi", "salary": 900}
        pending = body(await client.call_tool("testprod.send_offer", offer))
        assert pending["status"] == "pending_approval"
        approval_id = pending["approval_id"]
        waiting = body(await client.call_tool("testprod.send_offer", offer))
        assert waiting["status"] == "pending_approval"
        assert waiting["approval_id"] == approval_id
        assert body(await client.call_tool("testprod.list_offers", {}))["offers"] == []

        seen = await core.http.get(f"{V1}/approvals/{approval_id}", headers=owner.auth())
        assert seen.json()["payload"] == offer
        assert seen.json()["action"] == "testprod.send_offer"
        assert set(seen.json()["editable"]) == {"job_id", "candidate", "salary"}
        approved = await core.http.post(
            f"{V1}/approvals/{approval_id}/decision",
            json={"decision": "approve", "edits": {"salary": 950}},
            headers=owner.auth(),
        )
        assert approved.status_code == 200, approved.text

        sent = await client.call_tool("testprod.send_offer", offer)
        assert not sent.is_error, sent
        assert body(sent)["status"] == "sent"
        assert body(sent)["offer"]["salary"] == 950
        offers = body(await client.call_tool("testprod.list_offers", {}))["offers"]
        assert [o["salary"] for o in offers] == [950]

        again = body(await client.call_tool("testprod.send_offer", offer))
        assert again["status"] == "pending_approval"
        assert again["approval_id"] != approval_id

        # memory through the gateway, visible to the person in Core
        kept = body(await client.call_tool("core.remember", {"key": "panel", "value": "Reza"}))
        assert kept["key"] == "panel"
        recalled = body(await client.call_tool("core.recall", {"query": "panel"}))
        assert [m["value"] for m in recalled["items"]] == ["Reza"]

        missing = await client.call_tool("testprod.delete_everything", {})
        assert missing.is_error

    assert browser.consented
    assert storage.client is not None
    assert storage.client.client_id.startswith("cli_")

    done = await core.http.get(f"{V1}/approvals/{approval_id}", headers=owner.auth())
    assert done.json()["outcome"] == "executed"
    ledger = await core.http.get(f"{V1}/agents/ledger", headers=owner.auth())
    entries = [e for e in ledger.json()["items"] if e["action"] == "testprod.send_offer"]
    assert len(entries) == 1
    assert entries[0]["approval_id"] == approval_id
    assert entries[0]["agent"] == agent
    memory = await core.http.get(f"{V1}/agents/memory", headers=owner.auth())
    assert [m["key"] for m in memory.json()["items"]] == ["panel"]


async def test_mcp_tokens_without_an_org_or_for_a_stranger_org(core: Core) -> None:
    loner = await sign_up(core, "No Org Person")
    storage = Storage()
    browser = Browser(loner)
    client = mcp_client(core, loner, storage, browser)
    with pytest.raises(Exception):  # noqa: B017,PT011 (the MCP client wraps the 403)
        async with client:
            await client.list_tools()
    assert storage.tokens is not None
    raw = await core.http.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {storage.tokens.access_token}",
        },
    )
    assert raw.status_code == 403
