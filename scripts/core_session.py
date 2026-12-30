"""Create disposable test owners using the Compose stack's Core, signup and Mailpit.

The fixture runs the public account, workspace, product installation and PKCE flows.
All addresses are generated for this process. It never reads an account file.
"""

import base64
import hashlib
import os
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import httpx


def loopback(value: str) -> str:
    parts = urlparse(value)
    if (
        parts.scheme != "http"
        or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parts.username is not None
        or parts.password is not None
        or parts.path not in {"", "/"}
        or parts.params
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Development checks require loopback HTTP origins.")
    return value.rstrip("/")


CORE = loopback(os.getenv("E2E_CORE", "http://localhost:8080"))
WEB = loopback(os.getenv("BASE_URL", "http://localhost:3500"))
API = loopback(os.getenv("E2E_API", "http://localhost:9500"))
MAILPIT = loopback(os.getenv("E2E_MAILPIT", "http://localhost:8025"))
WEB_CLIENT = "vaght-web"
REDIRECT = WEB + "/api/auth/callback"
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
    email: str,
    password: str,
    *,
    core: str = CORE,
    scope: str = SCOPES,
    client: str = WEB_CLIENT,
    redirect: str = REDIRECT,
    resource: str | None = None,
) -> dict[str, str]:
    """The token response of a person's code flow (``access_token``, ``refresh_token``…).
    ``resource`` (RFC 8707) adds an audience, e.g. ``{core}/mcp`` for Core's MCP gateway."""
    loopback(core)
    if not re.fullmatch(r"vaght-[a-f0-9]{20}@resana\.test", email):
        raise ValueError("Use a synthetic Vaght owner.")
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
        state = secrets.token_urlsafe(24)
        query = {
            "response_type": "code",
            "client_id": client,
            "redirect_uri": redirect,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if resource:
            query["resource"] = resource
        auth = web.get("/oauth/authorize", params=query)
        if auth.status_code not in (302, 303):
            raise RuntimeError(f"authorize refused: {auth.status_code}")
        location = auth.headers["location"]
        params = parse_qs(urlparse(location).query)
        if (
            location.split("?", 1)[0] != redirect
            or params.get("state") != [state]
            or not params.get("code")
        ):
            raise RuntimeError("Core declined the test client's authorization")
        code = params["code"][0]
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


@dataclass(frozen=True, repr=False)
class Owner:
    email: str
    password: str
    org: str

    def token(self, *, resource: str | None = None) -> str:
        return user_token(self.email, self.password, resource=resource)["access_token"]


def mailbox_code(address: str, *, timeout: float = 45) -> str:
    """Only accept a code in a message addressed to the exact test recipient."""
    if not re.fullmatch(r"vaght-[a-f0-9]{20}@resana\.test|98\d{10}@sms\.localhost", address):
        raise ValueError("Expected a generated development address.")
    stop = time.monotonic() + timeout
    with httpx.Client(base_url=MAILPIT, trust_env=False, timeout=5) as mailbox:
        while time.monotonic() < stop:
            result = mailbox.get(
                "/api/v1/search", params={"query": f"to:{address}"}
            ).raise_for_status()
            for row in result.json().get("messages") or []:
                if not any(to.get("Address") == address for to in row["To"]):
                    continue
                message = mailbox.get(f"/api/v1/message/{row['ID']}").raise_for_status()
                code = re.search(r"\b(\d{6})\b", message.json().get("Text") or "")
                if code:
                    return code[1]
            time.sleep(0.4)
    raise TimeoutError("No code from Core. Check Core worker delivery to Mailpit.")


def install_vaght(web: httpx.Client, org: str, access_token: str) -> None:
    """Install with the signed-in owner's existing permission and confirm the listed product."""
    loopback(str(web.base_url))
    if not re.fullmatch(r"[\w-]+", org):
        raise ValueError("Expected a workspace identifier.")
    path = f"/platform/v1/orgs/{org}/products"
    headers = {"Authorization": f"Bearer {access_token}"}
    installed = web.put(path + "/vaght", headers=headers)
    if installed.status_code not in {200, 201}:
        raise RuntimeError(f"Vaght installation failed ({installed.status_code})")

    def matches(item: object) -> bool:
        return (
            isinstance(item, dict) and item.get("org_id") == org and item.get("product") == "vaght"
        )

    if not matches(installed.json()):
        raise RuntimeError("Vaght installation receipt did not match this workspace.")
    listed = web.get(path, headers=headers)
    if listed.status_code != 200:
        raise RuntimeError(f"Vaght installation check failed ({listed.status_code})")
    data = listed.json()
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not any(matches(row) for row in items):
        raise RuntimeError("Vaght installation was not listed for this workspace.")


def new_owner() -> Owner:
    """Use the same verified account and workspace setup as a person using the web app."""
    email = f"vaght-{secrets.token_hex(10)}@resana.test"
    password = secrets.token_urlsafe(28) + "Aa9!"
    with httpx.Client(base_url=CORE, trust_env=False, timeout=30) as web:
        form = web.get("/signup").raise_for_status()
        sent = web.post(
            "/signup",
            data={
                "email": email,
                "name": "Vaght Host",
                "password": password,
                "accept": "yes",
                "csrf": _csrf(form.text),
            },
        ).raise_for_status()
        signed = web.post(
            "/signin/code/verify",
            data={
                "email": email,
                "code": mailbox_code(email),
                "purpose": "verify",
                "csrf": _csrf(sent.text),
            },
        )
        if signed.status_code not in {302, 303}:
            raise RuntimeError(f"Signup verification failed ({signed.status_code})")
        created = web.post(
            "/orgs/new",
            data={
                "name": "Vaght Scheduling",
                "csrf": _csrf(web.get("/orgs/new").text),
            },
        )
        org = re.fullmatch(r"/orgs/([\w-]+)", urlparse(created.headers.get("location", "")).path)
        if not org or created.status_code != 303:
            raise RuntimeError(f"Workspace creation failed ({created.status_code})")
    # Both embedded and standalone Core expose this public API. The embedded
    # release does not include the separate product-management HTML screen.
    installer = user_token(email, password, scope="openid profile core.orgs:write")
    with httpx.Client(base_url=CORE, trust_env=False, timeout=30) as client:
        install_vaght(client, org[1], installer["access_token"])
    return Owner(email, password, org[1])
