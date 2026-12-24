"""The world the Kadr platform tests ran in, rebuilt on the real Core: Resana staff, an org
(DigiNow) whose owner invited a member in every role, and a second org (ParsianTech) whose owner
is an outsider to the first. Everything is made the way people make it, through Core's web forms,
the e-mails Core sends (caught by Mailpit) and the OAuth code flow."""

import asyncio
import base64
import email
import hashlib
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import default as default_policy
from typing import Any, cast
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from harness import Core, Mailpit, _manifest_clients

from resana_core import outbox
from resana_core.services import comms, files, webhooks

PASSWORD = f"Kadr-{secrets.token_urlsafe(18)}-9a"
CSRF = re.compile(r'name="csrf" value="([^"]+)"')
CODE = re.compile(r"\b(\d{6})\b")
WEB = "kadr-web"
WEB_SECRET = f"{WEB}-dev-secret"
WEB_REDIRECT = next(c for c in _manifest_clients("kadr") if c["client_id"] == WEB)["redirect_uris"][
    0
]
AGENT_REDIRECT = "http://127.0.0.1:33418/callback"
KADR_SCOPES = (
    "kadr.jobs:read kadr.jobs:write kadr.applications:read kadr.applications:write "
    "kadr.candidates:read kadr.interviews:read kadr.offers:read kadr.reports:read"
)
AGENT_SCOPES = "kadr.jobs:read kadr.jobs:write kadr.applications:read kadr.reports:read"
PERSONAS: dict[str, tuple[str, str]] = {
    "negar": ("Negar Ahmadi", "owner"),
    "leila": ("Leila Sadeghi", "admin"),
    "sara": ("Sara Rezaei", "recruiter"),
    "ali": ("Ali Mohammadi", "hiring_manager"),
    "maryam": ("Maryam Karimi", "interviewer"),
    "reza": ("Reza Hosseini", "interviewer"),
    "amir": ("Amir Nouri", "viewer"),
    "kian": ("Kian Sharifi", "employee"),
}


def csrf_of(html: str) -> str:
    match = CSRF.search(html)
    assert match, "no form in the page"
    return match.group(1)


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def expiring(token: str, margin: int = 120) -> bool:
    claims = jwt.decode(token, options={"verify_signature": False})
    return int(claims["exp"]) - margin < time.time()


@dataclass
class Mail:
    """One message Mailpit caught, as the person would read it."""

    id: str
    subject: str
    text: str
    raw: bytes

    @property
    def code(self) -> str | None:
        match = CODE.search(self.text)
        return match.group(1) if match else None

    def link(self, pattern: str) -> str | None:
        match = re.search(pattern, self.text)
        return match.group(0) if match else None

    @property
    def message(self) -> EmailMessage:
        return cast(EmailMessage, email.message_from_bytes(self.raw, policy=default_policy))

    def attachment(self, content_type: str) -> bytes | None:
        for part in self.message.walk():
            if part.get_content_type() == content_type and not part.is_multipart():
                payload = part.get_payload(decode=True)
                return payload if isinstance(payload, bytes) else None
        return None


class Inbox:
    """Mailpit's view of one address, oldest message first (so an index taken before an action
    points at the first message the action sent)."""

    def __init__(self, mailpit: Mailpit) -> None:
        self._http = httpx.AsyncClient(base_url=mailpit.api, timeout=30)
        self._seen: dict[str, Mail] = {}

    async def to(self, address: str) -> list[Mail]:
        found = (
            await self._http.get("/api/v1/search", params={"query": f"to:{address}", "limit": 500})
        ).json()
        out: list[Mail] = []
        for summary in reversed(found.get("messages") or []):
            if not any(t["Address"].lower() == address.lower() for t in summary["To"] or []):
                continue
            mail = self._seen.get(summary["ID"])
            if mail is None:
                body = (await self._http.get(f"/api/v1/message/{summary['ID']}")).json()
                raw = (await self._http.get(f"/api/v1/message/{summary['ID']}/raw")).content
                mail = Mail(summary["ID"], body.get("Subject") or "", body.get("Text") or "", raw)
                self._seen[summary["ID"]] = mail
            out.append(mail)
        return out

    async def close(self) -> None:
        await self._http.aclose()


@dataclass
class Person:
    key: str
    name: str
    email: str
    browser: httpx.AsyncClient
    id: str = ""


@dataclass
class User:
    """An API caller: a person's bearer token (renewed when it nears expiry) or a service's."""

    client: httpx.AsyncClient
    headers: dict[str, str]
    bearer: Callable[[], Awaitable[str]] | None = None

    async def request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        fresh = {"Authorization": f"Bearer {await self.bearer()}"} if self.bearer else {}
        headers = {**self.headers, **fresh, **kw.pop("headers", {})}
        return await self.client.request(method, url, headers=headers, **kw)

    async def get(self, url: str, **kw: Any) -> httpx.Response:
        return await self.request("GET", url, **kw)

    async def post(self, url: str, **kw: Any) -> httpx.Response:
        return await self.request("POST", url, **kw)

    async def patch(self, url: str, **kw: Any) -> httpx.Response:
        return await self.request("PATCH", url, **kw)

    async def put(self, url: str, **kw: Any) -> httpx.Response:
        return await self.request("PUT", url, **kw)

    async def delete(self, url: str, **kw: Any) -> httpx.Response:
        return await self.request("DELETE", url, **kw)


@dataclass
class Stack:
    core: Core
    inbox: Inbox
    run_id: str
    people: dict[str, Person] = field(default_factory=dict)
    tokens: dict[tuple[str, str], str] = field(default_factory=dict)
    clients: list[httpx.AsyncClient] = field(default_factory=list)
    org: str = ""
    other_org: str = ""
    agent_client: str = ""

    @property
    def url(self) -> str:
        return self.core.base_url

    def uid(self, key: str) -> str:
        return self.people[key].id

    def browser(self) -> httpx.AsyncClient:
        client = httpx.AsyncClient(base_url=self.url, timeout=60, follow_redirects=False)
        self.clients.append(client)
        return client

    def api(self) -> httpx.AsyncClient:
        client = httpx.AsyncClient(base_url=self.url, timeout=60)
        self.clients.append(client)
        return client

    async def page(self, browser: httpx.AsyncClient, path: str) -> str:
        res = await browser.get(path)
        assert res.status_code == 200, (
            f"GET {path} -> {res.status_code} {res.headers.get('location', '')}: {res.text[:300]}"
        )
        match = CSRF.search(res.text)
        assert match, f"no form on {path}"
        return match.group(1)

    async def form(
        self, browser: httpx.AsyncClient, page: str, action: str, data: dict[str, str], **kw: Any
    ) -> httpx.Response:
        csrf = await self.page(browser, page)
        return await browser.post(action, data={**data, "csrf": csrf}, **kw)

    # ---- mail and the event pipeline ----------------------------------------------------------

    async def mail_to(self, address: str) -> list[Mail]:
        await self.settle()
        return await self.inbox.to(address)

    async def wait_mail(self, address: str, *, after: int, contains: str | None = None) -> Mail:
        for _ in range(100):
            await self.settle()
            for mail in (await self.inbox.to(address))[after:]:
                if contains is None or contains in mail.text or contains in mail.subject:
                    return mail
            await asyncio.sleep(0.1)
        raise AssertionError(f"no email for {address}")

    async def settle(self, rounds: int = 40) -> None:
        """Run what Core's worker role runs until nothing moves: the outbox relay, e-mail and
        SMS delivery, webhook delivery and file scans."""
        rt = self.core.rt
        for _ in range(rounds):
            moved = await outbox.relay_once(rt.sessionmaker, rt.publisher)
            moved += await comms.dispatch_due(rt)
            moved += await webhooks.dispatch_due(rt)
            moved += await files.scan_queued(rt)
            if not moved:
                return
        raise AssertionError("the event pipeline did not settle")

    # ---- people and orgs ----------------------------------------------------------------------

    def address(self, key: str) -> str:
        return f"{key}.{self.run_id}@diginow.example"

    async def signup(self, key: str, name: str, *, email_address: str | None = None) -> Person:
        browser = self.browser()
        address = email_address or self.address(key)
        before = len(await self.inbox.to(address))
        res = await self.form(
            browser,
            "/signup",
            "/signup",
            {"name": name, "email": address, "password": PASSWORD, "accept": "yes"},
        )
        assert res.status_code == 200, res.text[:300]
        mail = await self.wait_mail(address, after=before)
        csrf = CSRF.search(res.text)
        assert csrf
        res = await browser.post(
            "/signin/code/verify",
            data={
                "email": address,
                "code": mail.code or "",
                "purpose": "verify",
                "next": "",
                "csrf": csrf.group(1),
            },
        )
        assert res.status_code == 303, res.text[:300]
        person = Person(key, name, address, browser)
        person.id = await self.user_id(person)
        self.people[key] = person
        return person

    async def user_id(self, person: Person) -> str:
        token = await self.authorize(person, WEB, "openid profile email", secret=WEB_SECRET)
        info = await person.browser.get(
            "/oauth/userinfo", headers={"Authorization": f"Bearer {token}"}
        )
        assert info.status_code == 200, info.text
        return str(info.json()["sub"])

    async def create_org(self, person: Person, name: str, name_en: str) -> str:
        res = await self.form(
            person.browser,
            "/orgs/new",
            "/orgs/new",
            {"name": name, "name_en": name_en, "city": "Tehran"},
        )
        assert res.status_code == 303, res.text[:300]
        org_id = urlsplit(res.headers["location"]).path.rsplit("/", 1)[-1]
        # the owner installs Kadr, so Kadr's service token may act in the org
        owner = await self.as_account(person.key)
        installed = await owner.put(f"/platform/v1/orgs/{org_id}/products/kadr")
        assert installed.status_code in (200, 201), installed.text
        return org_id

    async def invite(self, owner: Person, org_id: str, key: str, name: str, role: str) -> Person:
        address = self.address(key)
        before = len(await self.inbox.to(address))
        res = await self.form(
            owner.browser,
            f"/orgs/{org_id}/members",
            f"/orgs/{org_id}/members/invite",
            {"email": address, "role": role, "name": name},
        )
        assert res.status_code == 303, res.text[:300]
        mail = await self.wait_mail(address, after=before)
        link = mail.link(r"/invitations/[A-Za-z0-9_-]+")
        assert link, mail.text
        browser = self.browser()
        res = await self.form(browser, link, f"{link}/signup", {"name": name, "password": PASSWORD})
        assert res.status_code == 200, res.text[:300]
        code_mail = await self.wait_mail(address, after=before + 1)
        csrf = CSRF.search(res.text)
        assert csrf
        res = await browser.post(
            "/signin/code/verify",
            data={
                "email": address,
                "code": code_mail.code or "",
                "purpose": "verify",
                "next": link,
                "csrf": csrf.group(1),
            },
        )
        assert res.status_code == 303, res.text[:300]
        res = await self.form(browser, link, f"{link}/accept", {})
        assert res.status_code == 303, res.text[:300]
        person = Person(key, name, address, browser)
        person.id = await self.user_id(person)
        self.people[key] = person
        return person

    async def staff_set_plan(self, org_id: str, plan_id: str) -> None:
        admin = self.people["admin"]
        res = await self.form(
            admin.browser, "/admin/orgs", f"/admin/orgs/{org_id}/plan", {"plan_id": plan_id}
        )
        assert res.status_code == 303, res.text[:300]

    # ---- tokens -------------------------------------------------------------------------------

    async def authorize(
        self,
        person: Person,
        client_id: str,
        scope: str,
        *,
        secret: str | None = None,
        redirect: str = WEB_REDIRECT,
    ) -> str:
        verifier, challenge = pkce()
        state = secrets.token_urlsafe(8)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect,
                "scope": scope,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        res = await person.browser.get(f"/oauth/authorize?{query}")
        if res.status_code == 200 and "/oauth/consent" in res.text:
            csrf = CSRF.search(res.text)
            assert csrf
            res = await person.browser.post(
                "/oauth/consent", data={"query": query, "decision": "allow", "csrf": csrf.group(1)}
            )
        assert res.status_code in (302, 303), res.text[:300]
        params = parse_qs(urlsplit(res.headers["location"]).query)
        assert params.get("state") == [state], res.headers["location"]
        data = {
            "grant_type": "authorization_code",
            "code": params["code"][0],
            "redirect_uri": redirect,
            "code_verifier": verifier,
            "client_id": client_id,
        }
        auth = (client_id, secret) if secret else None
        token = await self.core.http.post("/oauth/token", data=data, auth=auth)
        assert token.status_code == 200, token.text
        return str(token.json()["access_token"])

    async def register_agent(self) -> str:
        if not self.agent_client:
            res = await self.core.http.post(
                "/oauth/register",
                json={
                    "client_name": "Resana Assistant",
                    "redirect_uris": [AGENT_REDIRECT],
                    "token_endpoint_auth_method": "none",
                },
            )
            assert res.status_code == 201, res.text
            self.agent_client = str(res.json()["client_id"])
        return self.agent_client

    async def token(self, key: str, actor: str = "user") -> str:
        cache = (key, actor)
        if cache not in self.tokens or expiring(self.tokens[cache]):
            person = self.people[key]
            if actor == "agent":
                client = await self.register_agent()
                self.tokens[cache] = await self.authorize(
                    person, client, f"openid profile email {AGENT_SCOPES}", redirect=AGENT_REDIRECT
                )
            else:
                self.tokens[cache] = await self.authorize(
                    person,
                    WEB,
                    f"openid profile email offline_access {KADR_SCOPES}",
                    secret=WEB_SECRET,
                )
        return self.tokens[cache]

    def _bearer(self, key: str, actor: str = "user") -> Callable[[], Awaitable[str]]:
        async def current() -> str:
            return await self.token(key, actor)

        return current

    async def as_account(self, key: str, actor: str = "user") -> User:
        """A person calling the Platform API on their own account (no org)."""
        await self.token(key, actor)
        return User(self.api(), {}, self._bearer(key, actor))

    async def as_platform_user(self, key: str, org: str | None = None) -> User:
        """A person calling the Platform API in an org (``X-Resana-Org``)."""
        await self.token(key)
        return User(self.api(), {"X-Resana-Org": org or self.org}, self._bearer(key))

    async def as_service(self, client_id: str = "kadr", org: str | None = None) -> User:
        """A product's service client, with the org it acts in."""
        token = await self.core.service_token(client_id)
        headers = {"Authorization": f"Bearer {token}"}
        if org:
            headers["X-Resana-Org"] = org
        return User(self.api(), headers)

    async def close(self) -> None:
        for client in self.clients:
            await client.aclose()
        await self.inbox.close()


# Kadr's plans, as Kadr registers them at start-up (PUT /products/kadr with its manifest)
KADR_PLANS: dict[str, Any] = {
    "limits": {
        "active_jobs": {"fa": "آگهی فعال هم‌زمان", "en": "Active jobs at once", "kind": "count"},
        "seats": {"fa": "اعضای تیم", "en": "Team members", "kind": "count"},
        "sms_month": {"fa": "پیامک در ماه", "en": "SMS messages per month", "kind": "count"},
        "full_reports": {"fa": "گزارش‌های کامل", "en": "Full reports", "kind": "flag"},
    },
    "plans": [
        {
            "id": "kadr-free",
            "name_fa": "رایگان",
            "name_en": "Free",
            "price_month_irr": 0,
            "price_year_irr": 0,
            "default": True,
            "limits": {"active_jobs": 1, "seats": 3, "sms_month": 100, "full_reports": 0},
        },
        {
            "id": "kadr-team",
            "name_fa": "تیم",
            "name_en": "Team",
            "price_month_irr": 39000000,
            "price_year_irr": 374400000,
            "limits": {"active_jobs": 5, "seats": 15, "sms_month": 1000, "full_reports": 1},
        },
        {
            "id": "kadr-enterprise",
            "name_fa": "سازمانی",
            "name_en": "Enterprise",
            "price_month_irr": 0,
            "price_year_irr": 0,
            "public": False,
            "limits": {"active_jobs": None, "seats": None, "sms_month": None, "full_reports": 1},
        },
    ],
}


async def build(
    core: Core, staff_browser: httpx.AsyncClient, staff_id: str, staff_email: str
) -> Stack:
    """Kadr's plans; staff; DigiNow (enterprise plan) with its owner and a member in every role;
    and ParsianTech, whose owner belongs to no other org."""
    stack = Stack(core, Inbox(core.mailpit), "r" + secrets.token_hex(3))
    kadr = await stack.as_service("kadr")
    registered = await kadr.put("/platform/v1/products/kadr", json=KADR_PLANS)
    assert registered.status_code == 200, registered.text
    stack.people["admin"] = Person("admin", "Resana Staff", staff_email, staff_browser, staff_id)
    owner_name, _ = PERSONAS["negar"]
    owner = await stack.signup("negar", owner_name)
    stack.org = await stack.create_org(owner, "دیجی‌نو", "DigiNow")
    await stack.staff_set_plan(stack.org, "kadr-enterprise")
    for key, (name, role) in PERSONAS.items():
        if key != "negar":
            await stack.invite(owner, stack.org, key, name, role)
    parisa = await stack.signup("parisa", "Parisa Moradi")
    stack.other_org = await stack.create_org(parisa, "پارسیان‌تک", "ParsianTech")
    await stack.settle()
    return stack


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_resume(name: str, email_address: str | None, phone: str | None) -> bytes:
    """A real Word résumé, as people upload them."""
    import io

    from docx import Document

    doc = Document()
    for line in (
        name,
        "Senior Backend Developer",
        email_address,
        phone,
        "Tehran, Iran",
        "5 years of experience building software and scalable services",
        "Designed and built production services with Python and PostgreSQL",
        "Education: BSc in Computer Engineering",
    ):
        if line:
            doc.add_paragraph(line)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
