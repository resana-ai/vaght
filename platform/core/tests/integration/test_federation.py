"""Signing in with another identity provider, end to end against a real one (Dex).

Every step is what a browser does: Core's sign-in page links to the provider, Core sends the
browser to Dex with PKCE, state and nonce, the person signs in on Dex's own login form, Dex sends
the browser back with a code, and Core redeems it, verifies the id_token against Dex's published
keys and signs the person in.
"""

import base64
import hashlib
import html
import re
import secrets
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import httpx
from harness import Core, Dex, IdpPerson, _manifest_clients, authorize, sign_up
from sqlalchemy import select

from resana_core.models import FederatedIdentity, User
from resana_core.services import federation

PROVIDER = "dex"


def _browser(core: Core) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=core.base_url, follow_redirects=False, timeout=60)


def _csrf(page: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', page)
    assert match, "no csrf field in the page"
    return match.group(1)


async def _to_dex_login(browser: httpx.AsyncClient, response: httpx.Response) -> httpx.Response:
    for _ in range(6):
        if response.status_code not in (302, 303):
            break
        response = await browser.get(urljoin(str(response.url), response.headers["location"]))
    assert response.status_code == 200, response.text[:400]
    assert 'name="password"' in response.text, "Dex did not show its login form"
    return response


async def _start(core: Core, dex: Dex, browser: httpx.AsyncClient, next_url: str = "") -> str:
    """Open the provider link Core's sign-in page shows; returns the provider URL Core chose."""
    page = await browser.get("/signin", params={"next": next_url} if next_url else None)
    link = re.search(r'href="(/signin/dex[^"]*)"', page.text)
    assert link, "the sign-in page does not offer Dex"
    started = await browser.get(html.unescape(link.group(1)))
    assert started.status_code == 302, started.text[:400]
    location = started.headers["location"]
    assert location.startswith(f"{dex.issuer}/auth?")
    query = parse_qs(urlparse(location).query)
    assert query["client_id"] == [dex.client_id]
    assert query["redirect_uri"] == [f"{core.base_url}/signin/dex/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["nonce"]
    assert query["state"]
    assert set(query["scope"][0].split()) == {"openid", "email", "profile"}
    cookie = started.headers["set-cookie"]
    assert federation.COOKIE in cookie
    assert "HttpOnly" in cookie
    assert "Path=/signin/" in cookie
    assert "samesite=lax" in cookie.lower()
    return location


async def _at_dex(browser: httpx.AsyncClient, location: str, person: IdpPerson) -> str:
    """Sign in on Dex's own form; returns the callback URL Dex sends the browser back to."""
    form = await _to_dex_login(browser, await browser.get(location))
    action = re.search(r'<form[^>]*action="([^"]+)"', form.text)
    assert action, "Dex's login page has no form"
    response = await browser.post(
        urljoin(str(form.url), html.unescape(action.group(1))),
        data={"login": person.email, "password": person.password},
    )
    for _ in range(6):
        assert response.status_code in (302, 303), response.text[:400]
        target = urljoin(str(response.url), response.headers["location"])
        if "/signin/dex/callback" in target:
            return target
        response = await browser.get(target)
    raise AssertionError("Dex did not send the browser back to Core")


async def _sign_in(
    core: Core, dex: Dex, browser: httpx.AsyncClient, person: IdpPerson, next_url: str = ""
) -> httpx.Response:
    callback = await _at_dex(browser, await _start(core, dex, browser, next_url), person)
    return await browser.get(callback)


async def _me(core: Core, browser: httpx.AsyncClient) -> dict[str, object]:
    """Who this browser is signed in as, read the way a product reads it (OAuth code flow)."""
    token = await authorize(core, browser, "kadr-web")
    me = await core.http.get("/platform/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    body: dict[str, object] = me.json()
    return body


async def _identities(core: Core, email: str) -> list[FederatedIdentity]:
    async with core.rt.sessionmaker() as session:
        rows = await session.scalars(
            select(FederatedIdentity).where(FederatedIdentity.email == email)
        )
        return list(rows)


async def _user(core: Core, email: str) -> User:
    async with core.rt.sessionmaker() as session:
        found = (await session.scalars(select(User).where(User.email == email))).all()
    assert len(found) == 1, f"expected one account for {email}, found {len(found)}"
    return found[0]


async def test_a_new_person_signs_in_with_dex_and_gets_a_verified_account(
    core: Core, dex: Dex
) -> None:
    person = dex.people["newcomer"]
    async with _browser(core) as browser:
        signup = await browser.get("/signup")
        assert 'href="/signin/dex"' in signup.text
        assert "Continue with Dex" in signup.text
        done = await _sign_in(core, dex, browser, person)
        assert done.status_code == 303, done.text[:400]
        assert done.headers["location"] == "/orgs/new"
        cookies = done.headers.get_list("set-cookie")
        assert any(c.startswith(f"{core.rt.settings.session_cookie}=") for c in cookies)
        assert any(c.startswith(f"{federation.COOKIE}=") and "Max-Age=0" in c for c in cookies)
        me = await _me(core, browser)
        assert me["email"] == person.email
        assert me["email_verified"] is True
        first = me["sub"]

    user = await _user(core, person.email)
    assert user.email_verified_at is not None
    assert user.password_hash is None
    assert user.name == person.name
    [linked] = await _identities(core, person.email)
    assert (linked.provider, linked.user_id, linked.email_verified) == (PROVIDER, user.id, True)
    assert linked.profile.get("name") == person.name

    async with _browser(core) as again:
        done = await _sign_in(core, dex, again, person, next_url="/account/security")
        assert done.headers["location"] == "/account/security"
        assert (await _me(core, again))["sub"] == first
        security = await again.get("/account/security")
        assert security.status_code == 200
        assert "Linked sign-in accounts" in security.text
        assert person.email in security.text
        [linked] = await _identities(core, person.email)
        unlinked = await again.post(
            f"/account/linked/{linked.id}/unlink", data={"csrf": _csrf(security.text)}
        )
        assert unlinked.status_code == 303
        assert await _identities(core, person.email) == []

    async with _browser(core) as relinked:
        await _sign_in(core, dex, relinked, person)
        assert (await _me(core, relinked))["sub"] == first
        assert len(await _identities(core, person.email)) == 1
    await _user(core, person.email)


async def test_dex_sign_in_reaches_an_existing_account_by_its_verified_email(
    core: Core, dex: Dex
) -> None:
    person = dex.people["existing"]
    owner = await sign_up(core, "Existing Owner", email=person.email)
    async with _browser(core) as browser:
        done = await _sign_in(core, dex, browser, person, next_url="/account")
        assert done.headers["location"] == "/account"
        assert (await _me(core, browser))["sub"] == owner.user_id
    [linked] = await _identities(core, person.email)
    assert linked.user_id == owner.user_id
    user = await _user(core, person.email)
    assert user.password_hash is not None, "a verified account keeps its password"


async def test_an_unverified_account_goes_to_whoever_proves_the_address(
    core: Core, dex: Dex
) -> None:
    person = dex.people["claimed"]
    squatter_password = secrets.token_urlsafe(18) + "Aa1!"
    async with _browser(core) as squatter:
        page = await squatter.get("/signup")
        sent = await squatter.post(
            "/signup",
            data={
                "name": "Someone Else",
                "email": person.email,
                "password": squatter_password,
                "csrf": _csrf(page.text),
                "accept": "yes",
            },
        )
        assert sent.status_code == 200
    before = await _user(core, person.email)
    assert before.email_verified_at is None
    assert before.password_hash is not None

    async with _browser(core) as browser:
        done = await _sign_in(core, dex, browser, person)
        assert done.status_code == 303
        assert (await _me(core, browser))["sub"] == before.id
    after = await _user(core, person.email)
    assert after.email_verified_at is not None
    assert after.password_hash is None

    async with _browser(core) as squatter:
        page = await squatter.get("/signin")
        refused = await squatter.post(
            "/signin",
            data={"email": person.email, "password": squatter_password, "csrf": _csrf(page.text)},
        )
        assert refused.status_code == 401


async def test_a_product_sign_in_can_go_through_dex(core: Core, dex: Dex) -> None:
    """A signed-out person opens a product's "Sign in with Resana", chooses Dex on Core's sign-in
    page and lands back in the product's authorization request with a code."""
    person = dex.people["product"]
    client = next(c for c in _manifest_clients("kadr") if c["client_id"] == "kadr-web")
    redirect = client["redirect_uris"][0]
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    params = {
        "response_type": "code",
        "client_id": "kadr-web",
        "redirect_uri": redirect,
        "scope": "openid profile email",
        "state": secrets.token_urlsafe(8),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    async with _browser(core) as browser:
        asked = await browser.get(f"/oauth/authorize?{urlencode(params)}")
        assert asked.status_code in (302, 303)
        next_url = parse_qs(urlparse(asked.headers["location"]).query)["next"][0]
        assert next_url.startswith("/oauth/authorize?")
        back = await _sign_in(core, dex, browser, person, next_url=next_url)
        assert back.status_code == 303
        assert back.headers["location"] == next_url
        granted = await browser.get(next_url)
        assert granted.status_code in (302, 303), granted.text[:400]
        answer = parse_qs(urlparse(granted.headers["location"]).query)
        assert answer["state"] == [params["state"]]
        token = await core.http.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": answer["code"][0],
                "redirect_uri": redirect,
                "code_verifier": verifier,
            },
            auth=("kadr-web", "kadr-web-dev-secret"),
        )
        assert token.status_code == 200, token.text
        info = await core.http.get(
            "/oauth/userinfo", headers={"Authorization": f"Bearer {token.json()['access_token']}"}
        )
        assert info.json()["email"] == person.email


async def test_forged_replayed_and_cancelled_callbacks_are_refused(core: Core, dex: Dex) -> None:
    person = dex.people["forger"]
    async with _browser(core) as browser:
        assert (await browser.get("/signin/nowhere")).status_code == 404
        assert (await browser.get("/signin/nowhere/callback?code=x&state=y")).status_code == 404

        lost = await browser.get("/signin/dex/callback", params={"code": "x", "state": "y"})
        assert lost.status_code == 400
        assert "expired or was started in another browser" in lost.text

        cancelled = await browser.get(
            "/signin/dex/callback", params={"error": "access_denied", "state": "y"}
        )
        assert cancelled.status_code == 400
        assert "was cancelled" in cancelled.text

        callback = await _at_dex(browser, await _start(core, dex, browser), person)
        forged = callback.replace("state=", "state=forged", 1)
        refused = await browser.get(forged)
        assert refused.status_code == 400
        assert "expired or was started in another browser" in refused.text
        assert await _identities(core, person.email) == []

        location = await _start(core, dex, browser, next_url="https://evil.example/steal")
        sealed = browser.cookies.get(federation.COOKIE, path="/signin/")
        assert sealed
        callback = await _at_dex(browser, location, person)
        done = await browser.get(callback)
        assert done.status_code == 303
        assert done.headers["location"] == "/orgs/new", "an outside next URL is never followed"

        replayed = await browser.get(callback)
        assert replayed.status_code == 400, "the attempt cookie is gone after it was used"

        browser.cookies.set(federation.COOKIE, sealed, domain="127.0.0.1", path="/signin/")
        reused = await browser.get(callback)
        assert reused.status_code == 502, "Dex refuses a code that was already redeemed"
        assert "could not finish signing you in" in reused.text
    assert len(await _identities(core, person.email)) == 1
