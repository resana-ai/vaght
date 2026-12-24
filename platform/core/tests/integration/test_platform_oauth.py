"""Core's OAuth server, ported from Kadr's platform tests: discovery and signing keys; codes,
PKCE, refresh rotation with reuse detection, revocation and userinfo; the token endpoint refusing
bad clients and grants; authorize errors, consent and dynamic registration; logout redirects."""

import base64
import secrets
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from stack import AGENT_REDIRECT, WEB, WEB_REDIRECT, WEB_SECRET, Person, Stack, csrf_of, pkce

AUTH = (WEB, WEB_SECRET)


async def code_for(
    person: Person, client_id: str, scope: str, redirect: str = WEB_REDIRECT
) -> tuple[str, str]:
    verifier, challenge = pkce()
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": scope,
            "state": "s1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    res = await person.browser.get(f"/oauth/authorize?{query}")
    assert res.status_code == 303, res.text[:300]
    return parse_qs(urlsplit(res.headers["location"]).query)["code"][0], verifier


async def exchange(
    http: httpx.AsyncClient, code: str, verifier: str, **extra: Any
) -> httpx.Response:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": WEB_REDIRECT,
        "code_verifier": verifier,
        **extra,
    }
    return await http.post("/oauth/token", data=data, auth=AUTH)


async def refresh(http: httpx.AsyncClient, token: str, **extra: str) -> httpx.Response:
    data = {"grant_type": "refresh_token", "refresh_token": token, **extra}
    return await http.post("/oauth/token", data=data, auth=AUTH)


async def test_discovery_and_signing_keys(stack: Stack) -> None:
    http = stack.api()
    oidc = (await http.get("/.well-known/openid-configuration")).json()
    oauth = (await http.get("/.well-known/oauth-authorization-server")).json()
    assert oidc["issuer"] == oauth["issuer"] == stack.url
    assert "refresh_token" in oidc["grant_types_supported"]
    assert oidc["introspection_endpoint"] == f"{stack.url}/oauth/introspect"
    keys = (await http.get("/.well-known/jwks.json")).json()["keys"]
    assert keys
    assert keys == (await http.get("/oauth/jwks")).json()["keys"]
    assert all("d" not in k for k in keys)


async def test_codes_refresh_rotation_revocation_and_userinfo(stack: Stack) -> None:
    sara = stack.people["sara"]
    http = stack.api()
    code, verifier = await code_for(sara, WEB, "openid profile email offline_access")
    res = await exchange(http, code, "wrong-verifier-" + secrets.token_urlsafe(30))
    assert res.status_code == 400
    assert res.json()["error"] == "invalid_grant"
    code, verifier = await code_for(sara, WEB, "openid profile email offline_access")
    res = await exchange(http, code, verifier)
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    tokens = res.json()
    assert tokens["refresh_token"]
    assert tokens["id_token"]
    # a code used twice is a stolen code: the second use fails and burns what the first got
    assert (await exchange(http, code, verifier)).json()["error"] == "invalid_grant"
    burned = await refresh(http, tokens["refresh_token"])
    assert burned.json()["error"] == "invalid_grant"
    code, verifier = await code_for(sara, WEB, "openid profile email offline_access")
    tokens = (await exchange(http, code, verifier)).json()

    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    info = await http.get("/oauth/userinfo", headers=bearer)
    assert info.json()["email"] == sara.email
    posted = await http.post("/oauth/userinfo", headers=bearer)
    assert posted.json()["sub"] == info.json()["sub"]
    bad = await http.get("/oauth/userinfo", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401

    res = await refresh(http, tokens["refresh_token"], scope="openid email")
    assert res.status_code == 200, res.text
    rotated = res.json()
    assert rotated["refresh_token"] != tokens["refresh_token"]
    assert set(rotated["scope"].split()) <= {"openid", "email"}
    # replaying a rotated refresh token is theft: it fails and the whole family is revoked
    assert (await refresh(http, tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await refresh(http, rotated["refresh_token"])).json()["error"] == "invalid_grant"

    code, verifier = await code_for(sara, WEB, "openid offline_access")
    fresh = (await exchange(http, code, verifier)).json()
    res = await http.post("/oauth/revoke", data={"token": fresh["refresh_token"]}, auth=AUTH)
    assert res.status_code == 200
    assert (await refresh(http, fresh["refresh_token"])).json()["error"] == "invalid_grant"
    res = await http.post("/oauth/revoke", data={"token": "x"}, auth=(WEB, "wrong"))
    assert res.status_code == 401


async def test_token_endpoint_rejects_bad_clients_and_grants(stack: Stack) -> None:
    http = stack.api()
    res = await http.post("/oauth/token", data={"grant_type": "password"}, auth=AUTH)
    assert res.json()["error"] == "unsupported_grant_type"
    res = await http.post(
        "/oauth/token", data={"grant_type": "client_credentials"}, auth=("kadr", "wrong")
    )
    assert res.status_code == 401
    assert res.headers["www-authenticate"].startswith("Basic")
    res = await http.post(
        "/oauth/token",
        data={"grant_type": "client_credentials"},
        headers={"Authorization": "Basic " + base64.b64encode(b"\xff\xfe").decode()},
    )
    assert res.status_code == 401
    res = await http.post(
        "/oauth/token",
        data={"grant_type": "client_credentials", "scope": "platform kadr.jobs:read"},
        auth=("kadr", "kadr-dev-secret"),
    )
    assert res.status_code == 200, res.text
    assert "kadr.jobs:read" in res.json()["scope"].split()


async def test_authorize_errors_consent_and_registration(stack: Stack) -> None:
    sara = stack.people["sara"]
    _verifier, challenge = pkce()
    base = {
        "response_type": "code",
        "redirect_uri": WEB_REDIRECT,
        "scope": "openid",
        "state": "s2",
        "code_challenge": challenge,
    }
    res = await sara.browser.get(f"/oauth/authorize?{urlencode({**base, 'client_id': 'ghost'})}")
    assert res.status_code == 400
    no_pkce = {k: v for k, v in base.items() if k != "code_challenge"}
    res = await sara.browser.get(f"/oauth/authorize?{urlencode({**no_pkce, 'client_id': WEB})}")
    assert res.status_code == 400
    anonymous = stack.browser()
    res = await anonymous.get(
        f"/oauth/authorize?{urlencode({**base, 'client_id': WEB, 'prompt': 'none'})}"
    )
    assert res.status_code == 303
    assert parse_qs(urlsplit(res.headers["location"]).query)["error"] == ["login_required"]
    res = await anonymous.get(f"/oauth/authorize?{urlencode({**base, 'client_id': WEB})}")
    assert res.status_code == 303
    assert res.headers["location"].startswith("/signin?")

    http = stack.api()
    res = await http.post("/oauth/register", content=b"not json")
    assert res.status_code == 400
    res = await http.post("/oauth/register", json={"client_name": "No redirects"})
    assert res.status_code == 400
    res = await http.post(
        "/oauth/register",
        json={
            "client_name": "Deny Me",
            "redirect_uris": [AGENT_REDIRECT],
            "token_endpoint_auth_method": "none",
        },
    )
    assert res.status_code == 201, res.text
    agent = res.json()["client_id"]
    query = urlencode(
        {
            **base,
            "client_id": agent,
            "redirect_uri": AGENT_REDIRECT,
            "scope": "openid kadr.jobs:read",
        }
    )
    res = await sara.browser.get(f"/oauth/authorize?{query}&prompt=none")
    assert parse_qs(urlsplit(res.headers["location"]).query)["error"] == ["consent_required"]
    page = await sara.browser.get(f"/oauth/authorize?{query}")
    assert page.status_code == 200
    assert "Deny Me" in page.text
    res = await sara.browser.post(
        "/oauth/consent", data={"query": query, "decision": "deny", "csrf": csrf_of(page.text)}
    )
    assert parse_qs(urlsplit(res.headers["location"]).query)["error"] == ["access_denied"]


async def test_logout_returns_only_to_registered_addresses(stack: Stack) -> None:
    person = await stack.signup("logout", "Logout Person")
    allowed = "http://localhost:3000/"
    res = await person.browser.get(
        "/oauth/logout",
        params={"post_logout_redirect_uri": allowed, "client_id": WEB, "state": "bye"},
    )
    assert res.status_code == 303
    assert res.headers["location"].startswith(allowed)
    assert "state=bye" in res.headers["location"]
    assert (await person.browser.get("/account")).status_code == 303
    other = await stack.signup("logout2", "Second Logout")
    res = await other.browser.get(
        "/oauth/logout", params={"post_logout_redirect_uri": "https://evil.example/steal"}
    )
    assert res.status_code == 303
    assert "evil.example" not in res.headers["location"]
