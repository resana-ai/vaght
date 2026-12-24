"""OAuth scopes on every Platform API route and every Core MCP tool, walked from the route table.

``resana_core.scopes`` is the one table: each ``/platform/v1`` route names the scopes a token must
hold, for user and service tokens alike, and each ``core.*`` MCP tool names one. These tests fail
for a route that ships without an entry, call every route with a token that lacks its scope (403
``insufficient_scope`` with ``WWW-Authenticate``), check that the OpenAPI document publishes the
same table, that tokens get the scopes their manifest client lists, and that the MCP gateway
answers a tool error to a token without the tool's scope."""

import base64
import hashlib
import json
import re
import secrets
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import jwt
import pytest
from fastapi.routing import APIRoute
from harness import STAFF_SCOPE, Core, Person, authorize, new_org, sign_up
from stack import AGENT_REDIRECT, Stack

from resana_core import scopes
from resana_core.deps import caller
from resana_core.mcp.gateway import Principal

pytestmark = pytest.mark.integration

V1 = scopes.PREFIX


def _routes() -> list[APIRoute]:
    from resana_core.main import create_app
    from resana_core.settings import Settings

    def walk(routes: list[Any]) -> list[APIRoute]:
        out: list[APIRoute] = []
        for route in routes:
            inner = getattr(route, "original_router", None)
            if inner is not None:
                out += walk(inner.routes)
            elif isinstance(route, APIRoute) and route.path.startswith(V1):
                out.append(route)
        return out

    return walk(create_app(Settings()).router.routes)


def _operations() -> list[tuple[str, APIRoute]]:
    return sorted(
        ((method, route) for route in _routes() for method in route.methods),
        key=lambda item: (item[1].path, item[0]),
    )


def _calls_caller(route: APIRoute) -> bool:
    pending = [route.dependant]
    while pending:
        current = pending.pop()
        if current.call is caller:
            return True
        pending += current.dependencies
    return False


def _claims(token: str) -> dict[str, Any]:
    return dict(jwt.decode(token, options={"verify_signature": False}))


def test_every_platform_route_declares_its_scopes() -> None:
    operations = {(method, route.path): route for method, route in _operations()}
    undeclared = sorted(key for key in operations if scopes.required(*key) is None)
    assert not undeclared, f"Platform API routes with no entry in resana_core.scopes: {undeclared}"
    stale = sorted(set(scopes.ROUTE_SCOPES) - set(operations))
    assert not stale, f"scope entries for routes that do not exist: {stale}"
    unknown = sorted(
        {s for needed in scopes.ROUTE_SCOPES.values() for s in needed} - set(scopes.CORE_SCOPES)
    )
    assert not unknown, f"routes name scopes that are not Core scopes: {unknown}"
    for key, route in operations.items():
        if key in scopes.SIGNED:
            continue  # a signed link or a token: the route calls caller itself for a token
        public = scopes.required(*key) == scopes.PUBLIC
        # a public route takes no token at all; every other route checks one (through caller)
        assert public != _calls_caller(route), (key, "public" if public else "needs a token")
    assert set(scopes.TOOL_SCOPES.values()) <= set(scopes.CORE_SCOPES)
    assert set(scopes.AGENT) <= set(scopes.CORE_SCOPES)


def test_openapi_publishes_the_scope_table(core: Core) -> None:
    from resana_core.main import create_app

    document = create_app(core.rt.settings).openapi()
    scheme = document["components"]["securitySchemes"]["oauth2"]
    assert scheme["type"] == "oauth2"
    for flow in ("authorizationCode", "clientCredentials"):
        assert set(scheme["flows"][flow]["scopes"]) == set(scopes.CORE_SCOPES)
    assert scheme["flows"]["authorizationCode"]["authorizationUrl"].endswith("/oauth/authorize")
    seen = 0
    for path, item in document["paths"].items():
        for method, operation in item.items():
            if not path.startswith(V1) or not isinstance(operation, dict):
                continue
            seen += 1
            needed = list(scopes.security(method.upper(), path) or [])
            assert operation.get("security") == needed, (method, path)
            if needed:
                assert {"oauth2": []} not in needed
    assert seen == len(_operations())


async def _narrow_user(core: Core, person: Person, scope: str) -> str:
    """A token of the person through Kadr's web client asking for exactly ``scope``."""
    return await authorize(core, person.browser, "kadr-web", f"openid {scope}")


async def _narrow_service(core: Core, scope: str) -> str:
    response = await core.http.post(
        "/oauth/token",
        data={"grant_type": "client_credentials", "scope": scope},
        auth=("testprod-api", "dev-secret"),
    )
    assert response.status_code == 200, response.text
    granted = response.json()["scope"].split()
    assert [s for s in granted if s.startswith("core.")] == [scope], granted
    return str(response.json()["access_token"])


async def test_every_route_refuses_a_token_without_its_scope(core: Core) -> None:
    person = await sign_up(core, "Scope Walker")
    org = await new_org(core, person, f"Scope Walk {secrets.token_hex(3)}")
    # two unrelated scopes each: a route that needs one of them is called with the other
    tokens = {
        "service": {
            s: await _narrow_service(core, s) for s in ("core.reference:read", "core.dsr:write")
        },
        "user": {
            s: await _narrow_user(core, person, s)
            for s in ("core.reference:read", "core.calendar:write")
        },
    }
    failures: list[str] = []
    walked = 0
    for method, route in _operations():
        needed = scopes.required(method, route.path)
        assert needed is not None
        if not needed:
            continue
        path = re.sub(r"\{[^}]+\}", "x", route.path)
        for kind, by_scope in tokens.items():
            scope, token = next(
                (s, t) for s, t in by_scope.items() if not scopes.held([s]) & set(needed)
            )
            response = await core.http.request(
                method,
                path,
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Resana-Org": org,
                    "Idempotency-Key": secrets.token_hex(8),
                },
            )
            walked += 1
            expected = " ".join(needed)
            challenge = response.headers.get("www-authenticate", "")
            if (
                response.status_code != 403
                or response.json().get("code") != "CORE_INSUFFICIENT_SCOPE"
                or response.json().get("scope") != expected
                or challenge != f'Bearer error="insufficient_scope", scope="{expected}"'
            ):
                failures.append(
                    f"{method} {route.path} with a {kind} token holding {scope}: "
                    f"{response.status_code} {challenge!r} {response.text[:160]}"
                )
    assert not failures, "\n".join(failures)
    assert walked > 200

    # and the same tokens pass where they hold the scope
    holidays = await core.http.get(
        f"{V1}/reference/holidays",
        params={"year": 1405},
        headers={"Authorization": f"Bearer {tokens['user']['core.reference:read']}"},
    )
    assert holidays.status_code == 200, holidays.text
    holidays = await core.http.get(
        f"{V1}/reference/holidays",
        params={"year": 1405},
        headers={"Authorization": f"Bearer {tokens['service']['core.reference:read']}"},
    )
    assert holidays.status_code == 200, holidays.text


async def _service_scope(core: Core, client_id: str, scope: str | None) -> httpx.Response:
    data = {"grant_type": "client_credentials"}
    if scope is not None:
        data["scope"] = scope
    return await core.http.post(
        "/oauth/token", data=data, auth=(client_id, f"{client_id}-dev-secret")
    )


async def test_tokens_get_the_core_scopes_their_manifest_client_lists(
    core: Core, staff: Person
) -> None:
    # a service client: "platform" (or nothing) gets every core scope it lists
    for asked in ("platform", None, "kadr.jobs:read"):
        granted = (await _service_scope(core, "kadr", asked)).json()["scope"].split()
        assert {"core.jobs:write", "core.webhooks:write", "core.dsr:write"} <= set(granted), asked
        assert "core.outreach:write" not in granted
        assert "core.admin" not in granted
    # naming a core scope narrows the token to the named ones it may hold
    narrow = (await _service_scope(core, "kadr", "platform core.jobs:read")).json()["scope"]
    assert [s for s in narrow.split() if s.startswith("core.")] == ["core.jobs:read"]
    refused = await _service_scope(core, "kadr", "core.outreach:write")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "invalid_scope"
    # a client that lists no core scope gets none
    bot = (await _service_scope(core, "fori-bot", None)).json()["scope"].split()
    assert not [s for s in bot if s.startswith("core.")]

    # Kadr's token holds core.jobs:write, not core.outreach:write
    kadr = (await _service_scope(core, "kadr", "platform")).json()["access_token"]
    refused = await core.http.post(
        f"{V1}/sequences",
        json={"name": "No", "steps": []},
        headers={"Authorization": f"Bearer {kadr}", "Idempotency-Key": secrets.token_hex(8)},
    )
    assert refused.status_code == 403, refused.text
    assert refused.headers["www-authenticate"] == (
        'Bearer error="insufficient_scope", scope="core.outreach:write"'
    )
    assert refused.json()["code"] == "CORE_INSUFFICIENT_SCOPE"

    # a person's token through a product's web client gets the client's defaults
    person = await sign_up(core, "Scope Person")
    claims = _claims(person.token)
    held = scopes.held(claims["scope"].split())
    assert {"openid", "core.me:read", "core.orgs:write"} <= held
    assert "core.admin" not in held
    assert "core" not in claims["aud"]
    # staff-only scopes are never defaults: staff name core.admin, and others do not get it
    assert "core.admin" in _claims(staff.token)["scope"].split()
    asked = await authorize(core, person.browser, "kadr-web", STAFF_SCOPE)
    assert "core.admin" not in _claims(asked)["scope"].split()
    org = await new_org(core, person, f"Scope Org {secrets.token_hex(3)}")
    admin = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=person.auth()
    )
    assert admin.status_code == 403, admin.text
    assert admin.json()["code"] == "CORE_INSUFFICIENT_SCOPE"

    # Pazira's new-hire portal lists only core.me:read
    portal = await authorize(core, person.browser, "pazira-portal", "openid profile")
    assert [s for s in _claims(portal)["scope"].split() if s.startswith("core.")] == [
        "core.me:read"
    ]
    me = await core.http.get(f"{V1}/me", headers={"Authorization": f"Bearer {portal}"})
    assert me.status_code == 200, me.text
    orgs = await core.http.get(f"{V1}/orgs/{org}", headers={"Authorization": f"Bearer {portal}"})
    assert orgs.status_code == 403, orgs.text


# ---- MCP --------------------------------------------------------------------------------------


async def _mcp_token(core: Core, person: Person, client_id: str, scope: str) -> str:
    """A third-party MCP client's token for ``/mcp`` (the session's DCR-registered agent
    client), consented to by the person, asking for exactly ``scope``."""
    redirect = AGENT_REDIRECT
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "scope": scope,
        "state": "s",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": f"{core.base_url}/mcp",
    }
    page = await person.browser.get("/oauth/authorize", params=query)
    assert page.status_code == 200, page.text[:300]
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)
    assert csrf
    allowed = await person.browser.post(
        "/oauth/consent",
        data={"query": urlencode(query), "decision": "allow", "csrf": csrf.group(1)},
    )
    assert allowed.status_code in (302, 303), allowed.text[:300]
    code = parse_qs(urlparse(allowed.headers["location"]).query)["code"][0]
    token = await core.http.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": f"{core.base_url}/mcp",
        },
    )
    assert token.status_code == 200, token.text
    return str(token.json()["access_token"])


async def _rpc(core: Core, token: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    response = await core.http.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        },
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert "result" in body, body
    return dict(body["result"])


async def test_core_tools_need_their_scope(core: Core, stack: Stack) -> None:
    resource = (await core.http.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert set(scopes.AGENT) <= set(resource["scopes_supported"])

    person = await sign_up(core, "Mcp Scopes")
    await new_org(core, person, f"Mcp Scopes {secrets.token_hex(3)}")

    # a token with no core scope: the core tools are not listed, and calling one is a tool error
    client_id = await stack.register_agent()
    bare = await _mcp_token(core, person, client_id, "openid profile")
    listed = await _rpc(core, bare, "tools/list", {})
    assert not [t for t in listed["tools"] if t["name"].startswith("core.")]
    called = await _rpc(core, bare, "tools/call", {"name": "core.whoami", "arguments": {}})
    assert called["isError"] is True
    error = json.loads(called["content"][0]["text"])
    assert error["error"] == "insufficient_scope"
    assert error["scope"] == "core.me:read"

    # with the tool's scope (and only that one) the same call works
    narrow = await _mcp_token(core, person, client_id, "openid core.me:read")
    listed = await _rpc(core, narrow, "tools/list", {})
    assert [t["name"] for t in listed["tools"] if t["name"].startswith("core.")] == ["core.whoami"]
    called = await _rpc(core, narrow, "tools/call", {"name": "core.whoami", "arguments": {}})
    assert called.get("isError") is not True, called
    assert called["structuredContent"]["user_id"] == person.user_id
    other = await _rpc(core, narrow, "tools/call", {"name": "core.recall", "arguments": {}})
    assert json.loads(other["content"][0]["text"])["scope"] == "core.agents:read"

    # an agent run can use only what the token that started it held
    assert person.org_id
    principal = Principal(
        user_id=person.user_id,
        org_id=person.org_id,
        agent="agt_scope",
        client_id="kadr-web",
        scope="openid core.agents:write",
    )
    outcome = await core.rt.ai.tools.call(principal, "core.whoami", {})
    assert (outcome.status, outcome.error, outcome.scope) == (
        "denied",
        "insufficient_scope",
        "core.me:read",
    )
    # :write includes :read
    recalled = await core.rt.ai.tools.call(principal, "core.recall", {})
    assert recalled.status == "ok", recalled
