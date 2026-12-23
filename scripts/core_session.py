"""Sign in the demo person on a running Resana Core and get tokens, the way the web app does.

Used by ``scripts/live_check.py`` and the Playwright demo. Needs only httpx. Core's own pages take
the e-mail and password (``/signin``), then the OAuth code flow with PKCE runs for ``vaght-web``.
"""

import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlparse

import httpx

CORE = "http://core.localhost:8080"
WEB_CLIENT = "vaght-web"
REDIRECT = "http://vaght.localhost:3500/api/auth/callback"
DEMO_EMAIL = "negar@diginow.example"
DEMO_PASSWORD = "Resana-Demo-2026!"  # noqa: S105 - the seeded demo person of the dev stack
SCOPES = (
    "openid profile email offline_access vaght.availability:read vaght.event_types:read "
    "vaght.event_types:write vaght.schedules:read vaght.schedules:write vaght.calendars:write "
    "vaght.bookings:read vaght.bookings:write vaght.links:write vaght.teams:write "
    "vaght.reports:read core.me:write core.orgs:write core.approvals:write core.notifications:read"
)


def _csrf(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    if match is None:
        raise RuntimeError("no csrf field on the sign-in page")
    return match.group(1)


def user_token(
    email: str = DEMO_EMAIL,
    password: str = DEMO_PASSWORD,
    *,
    core: str = CORE,
    scope: str = SCOPES,
    client: str = WEB_CLIENT,
    redirect: str = REDIRECT,
    resource: str | None = None,
) -> dict[str, str]:
    """The token response of a person's code flow (``access_token``, ``refresh_token``…).
    ``resource`` (RFC 8707) adds an audience, e.g. ``{core}/mcp`` for Core's MCP gateway."""
    with httpx.Client(base_url=core, follow_redirects=False, trust_env=False, timeout=30) as web:
        page = web.get("/signin")
        signed = web.post(
            "/signin", data={"email": email, "password": password, "csrf": _csrf(page.text)}
        )
        if signed.status_code not in (302, 303):
            raise RuntimeError(f"sign-in refused: {signed.status_code}")
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        query = {
            "response_type": "code",
            "client_id": client,
            "redirect_uri": redirect,
            "scope": scope,
            "state": "live",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if resource:
            query["resource"] = resource
        auth = web.get("/oauth/authorize", params=query)
        if auth.status_code not in (302, 303):
            raise RuntimeError(f"authorize refused: {auth.status_code} {auth.text[:200]}")
        code = parse_qs(urlparse(auth.headers["location"]).query)["code"][0]
        token = web.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect,
                "code_verifier": verifier,
                "client_id": client,
                **({"resource": resource} if resource else {}),
            },
        )
        token.raise_for_status()
        body: dict[str, str] = token.json()
        return body


def service_token(
    client: str = "vaght-api",
    secret: str = "vaght-api-dev-secret",  # noqa: S107 - dev default of the manifest client
    *,
    core: str = CORE,
    scope: str = "platform",
    audience: str | None = None,
) -> dict[str, str]:
    data = {"grant_type": "client_credentials", "scope": scope}
    if audience:
        data["audience"] = audience
    response = httpx.post(f"{core}/oauth/token", data=data, auth=(client, secret), trust_env=False)
    response.raise_for_status()
    body: dict[str, str] = response.json()
    return body
