"""OAuth edge cases, ported from Kadr's platform tests: the token endpoint refuses unknown and
public clients and codes bound to another redirect; the ID token carries the nonce and session;
authorize enforces redirect, response type and PKCE rules, lets loopback apps use any port, and
asks again when an app wants more; dynamic registration checks client metadata. Each page's
form-action names only where its forms can end: Core itself, plus the registered redirect_uri
an authorization request resumes at."""

from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from stack import AGENT_REDIRECT, WEB, WEB_REDIRECT, WEB_SECRET, Stack, csrf_of, pkce

AUTH = (WEB, WEB_SECRET)


def authorize_query(client_id: str, redirect: str, scope: str, **extra: str) -> tuple[str, str]:
    verifier, challenge = pkce()
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": scope,
            "state": "edge",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **extra,
        }
    )
    return query, verifier


def form_action(res: httpx.Response) -> list[str]:
    """The sources of the page's Content-Security-Policy form-action directive."""
    policy = res.headers["content-security-policy"]
    directive = next(d for d in policy.split(";") if d.strip().startswith("form-action"))
    return directive.split()[1:]


def code_from(res: httpx.Response) -> str:
    assert res.status_code == 303, res.text[:300]
    return parse_qs(urlsplit(res.headers["location"]).query)["code"][0]


async def test_token_endpoint_refuses_wrong_clients_and_codes(stack: Stack) -> None:
    sara = stack.people["sara"]
    http = stack.api()
    res = await http.post(
        "/oauth/token", data={"grant_type": "client_credentials"}, auth=("ghost", "nope")
    )
    assert res.status_code == 401
    assert res.json()["error"] == "invalid_client"
    res = await http.post(
        "/oauth/token", data={"grant_type": "client_credentials", "client_id": WEB}
    )
    assert res.status_code == 401
    agent = await stack.register_agent()
    res = await http.post(
        "/oauth/token", data={"grant_type": "client_credentials", "client_id": agent}
    )
    assert res.json()["error"] == "unauthorized_client"
    res = await http.post(
        "/oauth/token",
        data={"grant_type": "authorization_code", "code": "nope", "redirect_uri": WEB_REDIRECT},
        auth=AUTH,
    )
    assert res.json()["error"] == "invalid_grant"
    res = await http.post(
        "/oauth/token", data={"grant_type": "refresh_token", "refresh_token": "nope"}, auth=AUTH
    )
    assert res.json()["error"] == "invalid_grant"

    query, verifier = authorize_query(WEB, WEB_REDIRECT, "profile kadr.jobs:read", nonce="n-123")
    code = code_from(await sara.browser.get(f"/oauth/authorize?{query}"))
    res = await http.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://localhost:3000/elsewhere",
            "code_verifier": verifier,
        },
        auth=AUTH,
    )
    assert res.json()["error"] == "invalid_grant"
    code = code_from(await sara.browser.get(f"/oauth/authorize?{query}"))
    res = await http.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": WEB_REDIRECT,
            "code_verifier": verifier,
        },
        auth=AUTH,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert "openid" in body["scope"].split()
    claims = jwt.decode(body["id_token"], options={"verify_signature": False})
    assert claims["nonce"] == "n-123"
    assert claims["sid"]


async def test_authorize_redirect_rules_and_growing_consent(stack: Stack) -> None:
    sara = stack.people["sara"]
    for extra, redirect in (
        ({}, "https://evil.example/callback"),
        ({"response_type": "token"}, WEB_REDIRECT),
        ({"code_challenge_method": "plain"}, WEB_REDIRECT),
    ):
        query, _ = authorize_query(WEB, redirect, "openid", **extra)
        res = await sara.browser.get(f"/oauth/authorize?{query}")
        assert res.status_code == 400, extra

    res = await stack.api().post(
        "/oauth/register",
        json={
            "client_name": "Loopback Tool",
            "redirect_uris": [AGENT_REDIRECT],
            "token_endpoint_auth_method": "none",
        },
    )
    assert res.status_code == 201, res.text
    tool = res.json()["client_id"]

    # RFC 8252: a native app's loopback redirect may use any port
    other_port = "http://127.0.0.1:40123/callback"
    query, _ = authorize_query(tool, other_port, "openid kadr.jobs:read")
    page = await sara.browser.get(f"/oauth/authorize?{query}")
    assert page.status_code == 200
    assert "Loopback Tool" in page.text
    # the consent form ends in a redirect to this request's loopback app, and nowhere else
    assert form_action(page) == ["'self'", "http://127.0.0.1:40123"]
    res = await sara.browser.post(
        "/oauth/consent", data={"query": query, "decision": "allow", "csrf": csrf_of(page.text)}
    )
    assert res.headers["location"].startswith(other_port)
    code_from(res)
    again, _ = authorize_query(tool, AGENT_REDIRECT, "openid kadr.jobs:read")
    assert (await sara.browser.get(f"/oauth/authorize?{again}")).status_code == 303
    wider, _ = authorize_query(tool, AGENT_REDIRECT, "openid kadr.jobs:read kadr.reports:read")
    page = await sara.browser.get(f"/oauth/authorize?{wider}")
    assert page.status_code == 200
    res = await sara.browser.post(
        "/oauth/consent", data={"query": wider, "decision": "allow", "csrf": csrf_of(page.text)}
    )
    code_from(res)
    assert (await sara.browser.get(f"/oauth/authorize?{wider}")).status_code == 303
    wrong_path, _ = authorize_query(tool, "http://127.0.0.1:33418/elsewhere", "openid")
    assert (await sara.browser.get(f"/oauth/authorize?{wrong_path}")).status_code == 400


async def test_dynamic_registration_checks_metadata(stack: Stack) -> None:
    http = stack.api()
    for metadata in (
        {"redirect_uris": ["https://tool.example/cb#frag"]},
        {"redirect_uris": ["tool.example/cb"]},
        {"redirect_uris": ["http://tool.example/cb"]},
        # no Content-Security-Policy form-action can name an IPv6 literal, so the browser could
        # never be sent there after the consent form
        {"redirect_uris": ["http://[::1]:8765/cb"]},
        {"redirect_uris": ["https://[2001:db8::1]/cb"]},
        {"redirect_uris": [AGENT_REDIRECT], "token_endpoint_auth_method": "private_key_jwt"},
    ):
        res = await http.post("/oauth/register", json={"client_name": "Bad", **metadata})
        assert res.status_code == 400, metadata
    res = await http.post(
        "/oauth/register",
        json={
            "client_name": "Server Tool",
            "redirect_uris": ["https://tool.example/callback", "http://localhost:8765/cb"],
            "token_endpoint_auth_method": "client_secret_basic",
            "scope": "openid kadr.jobs:read",
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["client_secret"]
    assert body["client_secret_expires_at"] == 0
    assert body["scope"] == "openid kadr.jobs:read"
    res = await http.post(
        "/oauth/token",
        data={"grant_type": "client_credentials"},
        auth=(body["client_id"], "wrong-secret"),
    )
    assert res.status_code == 401
    res = await http.post(
        "/oauth/revoke", data={"token": "unknown"}, auth=(body["client_id"], "wrong")
    )
    assert res.status_code == 401
    res = await http.post(
        "/oauth/revoke", data={"token": "unknown"}, auth=(body["client_id"], body["client_secret"])
    )
    assert res.status_code == 200


async def test_form_action_names_only_where_a_form_can_end(stack: Stack) -> None:
    sara = stack.people["sara"]
    anonymous = stack.browser()
    # pages whose forms all answer on Core itself
    assert form_action(await sara.browser.get("/account")) == ["'self'"]
    assert form_action(await anonymous.get("/jobs")) == ["'self'"]
    assert form_action(await anonymous.get("/signin")) == ["'self'"]

    # a sign-in that resumes an authorization request ends, after Core's redirects, at the app
    query, _ = authorize_query(WEB, WEB_REDIRECT, "openid")
    resume = f"/oauth/authorize?{query}"
    app = "{0.scheme}://{0.netloc}".format(urlsplit(WEB_REDIRECT))
    for path in ("/signin", "/signup"):
        page = await anonymous.get(path, params={"next": resume})
        assert page.status_code == 200
        assert form_action(page) == ["'self'", app], path
    # also when the form comes back with an error (the next travels in the posted form)
    page = await anonymous.get("/signin", params={"next": resume})
    res = await anonymous.post(
        "/signin",
        data={
            "email": sara.email,
            "password": "not-the-password",
            "next": resume,
            "csrf": csrf_of(page.text),
        },
    )
    assert res.status_code in (400, 401, 403), res.status_code
    assert form_action(res) == ["'self'", app]

    # a redirect_uri the client never registered, or an unknown client, adds nothing
    for client_id, redirect in ((WEB, "https://evil.example/callback"), ("ghost", WEB_REDIRECT)):
        forged, _ = authorize_query(client_id, redirect, "openid")
        page = await anonymous.get("/signin", params={"next": f"/oauth/authorize?{forged}"})
        assert form_action(page) == ["'self'"], client_id
