"""Ownership on every Platform API route that names a record, walked from the route table.

Each route that takes an id (in its path, query or body) either has probes here or a documented
exemption, and ``test_every_route_that_takes_an_id_is_walked_or_exempt`` fails for a new route
that has neither. The probes create each record as its owning product A in org 1 and call it as
product B (installed in org 1 too), as A naming org 2 (where A is installed as well), and, where
people may call the route, as a person outside org 1: every one of them gets 404, never 403, so ids
cannot be probed. Then the owner's own calls succeed, which shows the 404s were about ownership.
Routes on ``/orgs/{org_id}`` answer 404 to people outside the org and 403 to a product that is not
installed there (``org_not_installed``)."""

import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.routing import APIRoute
from harness import Core, Person, new_org, service, sign_up
from pydantic import BaseModel
from test_company_verification import _national_id

from resana_core.kit.ids import new_id
from resana_core.models import Connection, Sandbox

pytestmark = pytest.mark.integration

V1 = "/platform/v1"

# Routes that take an id but are not ownership checks, and why. Everything else is walked below.
EXEMPT: dict[tuple[str, str], str] = {
    ("PUT", "/files/{file_id}/content"): "a signed URL: the signature is the credential",
    ("GET", "/files/{file_id}/content"): "a signed URL: the signature is the credential",
    ("PUT", "/ai/prompts/{prompt_id:path}"): "a product writes only under prompts/<its id>/ "
    "(another product's name is refused 403 by ai.register_prompt; names are public)",
    ("POST", "/grants"): "the product attests the person's consent; the grant is the caller's own",
    ("POST", "/ai/openai/v1/chat/completions"): "raw chat on the caller's own budget: this "
    "route ignores prompt_id, and run_id only labels the caller's trace",
    ("GET", "/approvals"): "run_id filters the caller's own list, scoped to org and product",
    ("GET", "/agents/ledger"): "run_id filters the caller's own ledger",
    ("POST", "/agents/ledger"): "run and approval ids are references the product records in its "
    "own ledger; nothing they name is read or changed",
    ("PUT", "/agents/autonomy-profiles/{agent}"): "names an agent of the caller's own product",
    ("PUT", "/products/{product_id}"): "the public product registry: another product's id is 403",
    ("GET", "/products/{product_id}"): "the public product registry",
    ("PUT", "/hires/{ref_id}"): "ids are per product: a product writes its own (product, ref_id)",
    ("GET", "/products/{product}/hires/{ref_id}"): "a consented read across products: 403 "
    "consent_required without the person's grant (test_platform_products)",
    ("GET", "/reference/labor-law/packs/{version}"): "public reference data",
    ("GET", "/profiles/{profile_id}"): "a profile its person made discoverable; contact details "
    "only after the person accepts that org's request (test_outreach)",
    ("POST", "/admin/orgs/{org_id}/verification"): "Resana staff only (403 for anyone else)",
    ("POST", "/orgs/{org_id}/subscription"): "Resana staff only (403 for anyone else)",
}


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


# product B in every case: the test product, whose client may hold every core scope, so a probe
# passes the scope check and meets the ownership check it is about
OTHER = "testprod-api"


def _is_id(name: str) -> bool:
    return name.endswith(("_id", "_ids")) or name in ("id", "ids")


def _takes_an_id(route: APIRoute) -> bool:
    """A path parameter of any name, or a query parameter or body field named like an id."""
    dependant = route.dependant
    if dependant.path_params:
        return True
    pending = [dependant]
    while pending:
        current = pending.pop()
        if any(_is_id(p.name) and p.name != "org_id" for p in current.query_params):
            return True
        pending += current.dependencies
    for body in dependant.body_params:
        model = body.field_info.annotation
        if isinstance(model, type) and issubclass(model, BaseModel):
            if any(_is_id(name) and name != "org_id" for name in model.model_fields):
                return True
        elif _is_id(body.name):
            return True
    return False


def _id_routes() -> set[tuple[str, str]]:
    return {
        (method, route.path.removeprefix(V1))
        for route in _routes()
        if _takes_an_id(route)
        for method in route.methods
    }


@dataclass
class Probe:
    route: tuple[str, str]
    path: str
    headers: dict[str, str]
    json: Any = None
    params: dict[str, str] | None = None
    expect: int = 404
    check: Callable[[httpx.Response], bool] | None = None
    who: str = ""

    def describe(self) -> str:
        return f"{self.route[0]} {self.path} as {self.who}"


@dataclass
class World:
    core: Core
    owner1: Person
    org1: str
    owner2: Person
    org2: str
    solo: Person
    outsiders: list[Probe] = field(default_factory=list)
    owners: list[Probe] = field(default_factory=list)

    async def as_product(self, client_id: str, org: str) -> dict[str, str]:
        return await service(self.core, client_id, org)

    def stranger(self) -> dict[str, str]:
        """A person outside org 1 (the owner of org 2), naming their own org."""
        return self.owner2.auth(self.org2)

    def deny(
        self, method: str, template: str, path: str, headers: dict[str, str], who: str, **kw: Any
    ) -> None:
        self.outsiders.append(Probe((method, template), path, headers, who=who, **kw))

    def allow(
        self, method: str, template: str, path: str, headers: dict[str, str], expect: int, **kw: Any
    ) -> None:
        self.owners.append(
            Probe((method, template), path, headers, expect=expect, who="owner", **kw)
        )

    async def product_pair(
        self, a: str, b: str
    ) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """A in org 1, B in org 1 and A naming org 2."""
        return (
            await self.as_product(a, self.org1),
            await self.as_product(b, self.org1),
            await self.as_product(a, self.org2),
        )

    def against(
        self,
        method: str,
        template: str,
        path: str,
        b: dict[str, str],
        a2: dict[str, str],
        *,
        person: bool = False,
        **kw: Any,
    ) -> None:
        self.deny(method, template, path, b, "product B", **kw)
        self.deny(method, template, path, a2, "product A naming org 2", **kw)
        if person:
            self.deny(method, template, path, self.stranger(), "a person outside org 1", **kw)


async def _created(response: httpx.Response, *keys: str) -> Any:
    assert response.status_code in (200, 201, 202), response.text
    body = response.json()
    for key in keys:
        if key in body:
            return body[key]
    raise AssertionError(f"none of {keys} in {body}")


def _idem() -> dict[str, str]:
    return {"Idempotency-Key": secrets.token_hex(8)}


# ---- the cases ------------------------------------------------------------------------------


async def _tenancy(w: World) -> None:
    """``/orgs/{org_id}/…``: 404 to people outside, 403 to a product not installed there."""
    core, org1 = w.core, w.org1
    pazira = await w.as_product("pazira-api", org1)  # uninstalled from org 1 in the setup
    stranger = w.stranger()
    reads = [
        ("GET", "/orgs/{org_id}", f"/orgs/{org1}", None),
        ("GET", "/orgs/{org_id}/members", f"/orgs/{org1}/members", None),
        ("GET", "/orgs/{org_id}/verification", f"/orgs/{org1}/verification", None),
        ("GET", "/orgs/{org_id}/products", f"/orgs/{org1}/products", None),
        (
            "GET",
            "/orgs/{org_id}/members/{user_id}/product-roles",
            f"/orgs/{org1}/members/{w.owner1.user_id}/product-roles",
            None,
        ),
    ]
    writes = [
        (
            "POST",
            "/orgs/{org_id}/invitations",
            f"/orgs/{org1}/invitations",
            {"email": f"walk.{secrets.token_hex(3)}@resana.test", "role": "viewer"},
        ),
        ("POST", "/orgs/{org_id}/close", f"/orgs/{org1}/close", None),
        ("PUT", "/orgs/{org_id}/products/{product}", f"/orgs/{org1}/products/kadr", None),
        ("DELETE", "/orgs/{org_id}/products/{product}", f"/orgs/{org1}/products/kadr", None),
    ]
    for method, template, path, body in reads + writes:
        w.deny(method, template, path, stranger, "a person outside org 1", json=body)
        w.deny(
            method,
            template,
            path,
            pazira,
            "a product not installed in org 1",
            json=body,
            expect=403,
        )
    for method, template, path, _ in reads:
        w.allow(method, template, path, w.owner1.auth(org1), 200)

    # ids under the org: a manager of org 2 names org 2 and an id of org 1
    invited = await core.http.post(
        f"{V1}/orgs/{org1}/invitations",
        json={"email": f"walk.{secrets.token_hex(3)}@resana.test", "role": "viewer"},
        headers=w.owner1.auth(org1),
    )
    invitation = await _created(invited, "invitation_id", "id")
    org2, me = w.org2, w.owner1.user_id
    w.deny(
        "DELETE",
        "/orgs/{org_id}/invitations/{invitation_id}",
        f"/orgs/{org2}/invitations/{invitation}",
        stranger,
        "org 2's manager",
    )
    w.deny(
        "DELETE",
        "/orgs/{org_id}/invitations/{invitation_id}",
        f"/orgs/{org1}/invitations/{invitation}",
        stranger,
        "a person outside org 1",
    )
    w.allow(
        "DELETE",
        "/orgs/{org_id}/invitations/{invitation_id}",
        f"/orgs/{org1}/invitations/{invitation}",
        w.owner1.auth(org1),
        204,
    )
    w.deny(
        "PATCH",
        "/orgs/{org_id}/members/{user_id}",
        f"/orgs/{org2}/members/{me}",
        stranger,
        "org 2's manager",
        json={"role": "admin"},
    )
    w.deny(
        "DELETE",
        "/orgs/{org_id}/members/{user_id}",
        f"/orgs/{org2}/members/{me}",
        stranger,
        "org 2's manager",
    )
    w.deny(
        "PUT",
        "/orgs/{org_id}/members/{user_id}/product-roles",
        f"/orgs/{org2}/members/{me}/product-roles",
        stranger,
        "org 2's manager",
        json={"product": "kadr", "roles": []},
    )
    other = await w.as_product(OTHER, org1)
    w.deny(
        "GET",
        "/orgs/{org_id}/members/{user_id}/product-roles",
        f"/orgs/{org1}/members/{me}/product-roles",
        other,
        "product B asking for A's roles",
        params={"product": "kadr"},
    )
    # a verification request may attach only the org's own files
    w.deny(
        "POST",
        "/orgs/{org_id}/verification",
        f"/orgs/{org2}/verification",
        stranger,
        "org 2's manager attaching org 1's file",
        json={
            "legal_name": "Walk PJS",
            "national_id": _national_id(),
            "document_file_ids": [await _org_file(w, "kadr")],
        },
    )


async def _org_file(w: World, client_id: str) -> str:
    ticket = await w.core.http.post(
        f"{V1}/files",
        json={
            "filename": "walk.txt",
            "content_type": "text/plain",
            "size": 4,
            "purpose": "walk",
            "org_id": w.org1,
        },
        headers={**(await w.as_product(client_id, w.org1)), **_idem()},
    )
    file_id = str(await _created(ticket, "file_id", "id"))
    uploaded = await w.core.http.put(ticket.json()["upload_url"], content=b"walk")
    assert uploaded.status_code == 204, uploaded.text
    return file_id


async def _people(w: World) -> None:
    """People and their own requests: users, data requests, notifications, hand-offs."""
    core, solo = w.core, w.solo
    kadr = await w.as_product("kadr", w.org1)
    other = await w.as_product(OTHER, w.org1)
    # solo signed in to Kadr only, and belongs to no org
    w.deny("GET", "/users/{user_id}", f"/users/{solo.user_id}", other, "product B")
    w.allow("GET", "/users/{user_id}", f"/users/{solo.user_id}", kadr, 200)

    def nobody(r: httpx.Response) -> bool:
        return r.status_code == 202 and r.json()["accepted"] == 0

    w.deny(
        "POST",
        "/notifications",
        "/notifications",
        other,
        "product B (accepted: 0)",
        json={"user_ids": [solo.user_id], "title": "Hello"},
        check=nobody,
    )
    w.allow(
        "POST",
        "/notifications",
        "/notifications",
        kadr,
        202,
        json={"user_ids": [solo.user_id], "title": "Hello"},
        check=lambda r: r.status_code == 202 and r.json()["accepted"] == 1,
    )

    # a data request is answered by each product, with its own export file only
    asked = await core.http.post(
        f"{V1}/me/dsr", json={"kind": "access"}, headers={**solo.auth(), **_idem()}
    )
    dsr = await _created(asked, "dsr_id", "id")
    kadr_file = await _org_file(w, "kadr")
    w.deny(
        "POST",
        "/dsr/{dsr_id}/result",
        f"/dsr/{dsr}/result",
        other,
        "product B attaching A's file",
        json={"status": "done", "export_file_id": kadr_file},
    )
    w.allow(
        "POST",
        "/dsr/{dsr_id}/result",
        f"/dsr/{dsr}/result",
        kadr,
        202,
        json={"status": "done", "export_file_id": kadr_file},
    )
    leaver = await sign_up(core, "Walk Leaver")
    erasure = await core.http.post(
        f"{V1}/me/dsr", json={"kind": "delete"}, headers={**leaver.auth(), **_idem()}
    )
    erasure_id = await _created(erasure, "dsr_id", "id")
    w.deny(
        "POST",
        "/me/dsr/{dsr_id}/cancel",
        f"/me/dsr/{erasure_id}/cancel",
        w.stranger(),
        "another person",
    )
    w.allow("POST", "/me/dsr/{dsr_id}/cancel", f"/me/dsr/{erasure_id}/cancel", leaver.auth(), 200)

    # hand-offs: a product hands only its own files, and only the target product claims
    w.deny(
        "POST",
        "/products/{product}/handoffs",
        "/products/pazira/handoffs",
        other,
        "product B handing A's file",
        json={"file_id": kadr_file, "user_id": w.owner1.user_id, "purpose": "import"},
    )
    ticket = await core.http.post(
        f"{V1}/files",
        json={"filename": "cv.txt", "content_type": "text/plain", "size": 9},
        headers={**solo.auth(), **_idem()},
    )
    await core.http.put(ticket.json()["upload_url"], content=b"my resume")
    started = await core.http.post(
        f"{V1}/products/kadr/handoffs",
        json={"file_id": ticket.json()["file_id"], "purpose": "import_resume"},
        headers={**solo.auth(), **_idem()},
    )
    handoff = await _created(started, "handoff_id", "id")
    w.deny("GET", "/handoffs/{handoff_id}", f"/handoffs/{handoff}", other, "product B")
    w.deny("GET", "/handoffs/{handoff_id}", f"/handoffs/{handoff}", w.stranger(), "another person")
    w.allow("GET", "/handoffs/{handoff_id}", f"/handoffs/{handoff}", kadr, 200)

    # a one-time code is the sending product's
    otp = await core.http.post(
        f"{V1}/otp",
        json={
            "destination": f"walk.{secrets.token_hex(3)}@resana.test",
            "channel": "email",
            "purpose": "apply",
        },
        headers={**kadr, **_idem()},
    )
    otp_id = await _created(otp, "otp_id", "id")
    w.deny(
        "POST",
        "/otp/{otp_id}/verify",
        f"/otp/{otp_id}/verify",
        other,
        "product B",
        json={"code": "000000"},
    )
    w.allow(
        "POST",
        "/otp/{otp_id}/verify",
        f"/otp/{otp_id}/verify",
        kadr,
        0,
        json={"code": "000000"},
        check=lambda r: r.status_code != 404,
    )


async def _files_and_messages(w: World) -> None:
    core = w.core
    kadr, other, kadr2 = await w.product_pair("kadr", OTHER)
    file_id = await _org_file(w, "kadr")
    for method, template, path in (
        ("GET", "/files/{file_id}", f"/files/{file_id}"),
        ("GET", "/files/{file_id}/url", f"/files/{file_id}/url"),
        ("GET", "/files/{file_id}/text", f"/files/{file_id}/text"),
        ("DELETE", "/files/{file_id}", f"/files/{file_id}"),
    ):
        w.against(method, template, path, other, kadr2, person=True)
    w.allow("GET", "/files/{file_id}", f"/files/{file_id}", kadr, 200)
    w.allow("GET", "/files/{file_id}/url", f"/files/{file_id}/url", kadr, 200)
    w.allow("GET", "/files/{file_id}/text", f"/files/{file_id}/text", kadr, 200)
    w.allow("DELETE", "/files/{file_id}", f"/files/{file_id}", kadr, 204)

    sent = await core.http.post(
        f"{V1}/messages",
        json={
            "channel": "email",
            "to": f"walk.{secrets.token_hex(3)}@resana.test",
            "subject": "Walk",
            "body": "A walk through the routes",
            "transactional": True,
        },
        headers={**kadr, **_idem()},
    )
    message = await _created(sent, "message_id", "id")
    w.against("GET", "/messages/{message_id}", f"/messages/{message}", other, kadr2)
    w.allow("GET", "/messages/{message_id}", f"/messages/{message}", kadr, 200)

    # a bot connection of org 1 is not org 2's to send through (connections are org-wide)
    connection = new_id("conn")
    async with core.rt.sessionmaker() as session, session.begin():
        session.add(
            Connection(
                id=connection,
                org_id=w.org1,
                provider="telegram",
                kind="channel",
                display_name="Walk channel",
                status="active",
                config={"chat_id": "@walk_channel", "title": "Walk"},
                created_by=w.owner1.user_id,
                verified_at=datetime.now(UTC),
            )
        )
    w.deny(
        "POST",
        "/messages",
        "/messages",
        kadr2,
        "product A naming org 2",
        json={
            "channel": "telegram",
            "chat_id": "@walk_channel",
            "text": "hi",
            "connection_id": connection,
        },
    )
    w.deny(
        "POST",
        "/connectors/{connection_id}/messages",
        f"/connectors/{connection}/messages",
        kadr2,
        "product A naming org 2",
        json={"text": "hi"},
    )
    # a bot replies and answers buttons for the product that takes its updates, in its org
    for path, body in (
        ("replies", {"chat_id": 6012345678, "text": "hi"}),
        ("callback-answers", {"callback_query_id": "4382bfdwdsb323b2d9"}),
    ):
        w.deny(
            "POST",
            f"/connectors/{{connection_id}}/{path}",
            f"/connectors/{connection}/{path}",
            kadr2,
            "product A naming org 2",
            json=body,
        )
        w.deny(
            "POST",
            f"/connectors/{{connection_id}}/{path}",
            f"/connectors/{connection}/{path}",
            kadr,
            "a product the bot's updates do not go to",
            json=body,
        )
    w.deny(
        "DELETE",
        "/connections/{connection_id}",
        f"/connections/{connection}",
        w.stranger(),
        "a person outside org 1",
    )
    w.allow(
        "DELETE",
        "/connections/{connection_id}",
        f"/connections/{connection}",
        w.owner1.auth(w.org1),
        204,
    )

    # a hook ping is the pinging product's, in its org
    testprod, _, testprod2 = await w.product_pair("testprod-api", "kadr")
    pinged = await core.http.post(f"{V1}/messenger/hook/ping", headers=testprod)
    ping = await _created(pinged, "id")
    w.against(
        "GET",
        "/messenger/hook/pings/{ping_id}",
        f"/messenger/hook/pings/{ping}",
        kadr,
        testprod2,
        person=True,
    )
    w.allow(
        "GET", "/messenger/hook/pings/{ping_id}", f"/messenger/hook/pings/{ping}", testprod, 200
    )

    # calendar events and free/busy: the org's people, the product's events
    start = (datetime.now(UTC) + timedelta(days=30)).replace(microsecond=0)
    window = {"from": start.isoformat(), "to": (start + timedelta(days=1)).isoformat()}
    w.deny(
        "POST",
        "/connectors/calendar/free_busy",
        "/connectors/calendar/free_busy",
        kadr2,
        "product A naming org 2 and org 1's person",
        json={"user_ids": [w.owner1.user_id], **window},
    )
    w.allow(
        "POST",
        "/connectors/calendar/free_busy",
        "/connectors/calendar/free_busy",
        kadr,
        200,
        json={"user_ids": [w.owner1.user_id], **window},
    )
    made = await core.http.post(
        f"{V1}/connectors/calendar/create_event",
        json={
            "title": "Walk",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=1)).isoformat(),
        },
        headers={**kadr, **_idem()},
    )
    event = await _created(made, "event_id")
    template = "/connectors/{provider}/{action}"
    change = {"event_id": event, "title": "Walked", "send_invites": False}
    w.against("POST", template, "/connectors/calendar/update_event", other, kadr2, json=change)
    w.against(
        "POST",
        template,
        "/connectors/calendar/cancel_event",
        other,
        kadr2,
        json={"event_id": event},
    )
    w.allow("POST", template, "/connectors/calendar/update_event", kadr, 200, json=change)


async def _grants_and_marketplace(w: World, staff: Person) -> None:
    core, org1 = w.core, w.org1
    kadr, other, kadr2 = await w.product_pair("kadr", OTHER)
    granted = await core.http.post(
        f"{V1}/grants",
        json={"subject": f"user:{w.owner1.user_id}", "audience": org1, "purpose": "kadr.walk"},
        headers={**kadr, **_idem()},
    )
    grant = await _created(granted, "id")

    def unknown(r: httpx.Response) -> bool:
        return r.status_code == 200 and r.json()["valid"] is False

    w.against(
        "GET",
        "/grants/check",
        "/grants/check",
        other,
        kadr2,
        params={"grant_id": grant},
        check=unknown,
    )
    w.against("DELETE", "/grants/{grant_id}", f"/grants/{grant}", other, kadr2)
    w.allow(
        "GET",
        "/grants/check",
        "/grants/check",
        kadr,
        200,
        params={"grant_id": grant},
        check=lambda r: r.status_code == 200 and r.json()["valid"] is True,
    )
    w.allow("DELETE", "/grants/{grant_id}", f"/grants/{grant}", kadr, 204)

    # jobs and the applications to them belong to the job's product
    asked = await core.http.post(
        f"{V1}/orgs/{org1}/verification",
        json={"legal_name": "Walk Works PJS", "national_id": _national_id()},
        headers=w.owner1.auth(org1),
    )
    assert asked.status_code == 201, asked.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org1}/verification", json={"approve": True}, headers=staff.auth()
    )
    assert decided.status_code == 200, decided.text
    published = await core.http.post(
        f"{V1}/jobs",
        json={
            "external_id": f"walk-{secrets.token_hex(4)}",
            "title": "Walk engineer",
            "description_fa": "Walk every route of the platform and check who owns what.",
            "city": "Tehran",
        },
        headers={**kadr, **_idem()},
    )
    job = await _created(published, "id")
    w.against("PATCH", "/jobs/{job_id}", f"/jobs/{job}", other, kadr2, json={"status": "paused"})
    # a job off the board is its product's alone to read; an open one shows its public fields
    hidden = await core.http.post(
        f"{V1}/jobs",
        json={
            "external_id": f"walk-hidden-{secrets.token_hex(4)}",
            "title": "Walk planner",
            "description_fa": "Plan the walk of every route before anyone takes a step on it.",
            "city": "Tehran",
            "status": "paused",
        },
        headers={**kadr, **_idem()},
    )
    paused_job = await _created(hidden, "id")
    w.against("GET", "/jobs/{job_id}", f"/jobs/{paused_job}", other, kadr2)
    w.allow(
        "GET",
        "/jobs/{job_id}",
        f"/jobs/{paused_job}",
        kadr,
        200,
        check=lambda r: r.status_code == 200 and r.json()["status"] == "paused",
    )
    w.allow(
        "GET",
        "/jobs/{job_id}",
        f"/jobs/{job}",
        other,
        200,
        check=lambda r: r.status_code == 200 and "external_id" not in r.json(),
    )

    moaref = await w.as_product("moaref-api", org1)
    candidate = await sign_up(core, "Walk Candidate", client_id="moaref")
    consent = await core.http.post(
        f"{V1}/grants",
        json={
            "subject": f"user:{candidate.user_id}",
            "audience": org1,
            "purpose": "moaref.referral",
        },
        headers={**moaref, **_idem()},
    )
    referral = {
        "job_id": job,
        "candidate_user_id": f"user:{candidate.user_id}",
        "grant_id": await _created(consent, "id"),
        "note": "Walked with me.",
    }
    w.deny(
        "POST",
        "/applications",
        "/applications",
        await w.as_product("moaref-api", w.org2),
        "the referring product naming org 2 and org 1's job",
        json=referral,
    )
    applied = await core.http.post(
        f"{V1}/applications", json={**referral, "org_id": org1}, headers={**moaref, **_idem()}
    )
    application = await _created(applied, "id", "application_id")
    for method, template, path, body in (
        ("GET", "/applications/{application_id}", f"/applications/{application}", None),
        (
            "POST",
            "/applications/{application_id}/status",
            f"/applications/{application}/status",
            {"status": "reviewing"},
        ),
    ):
        w.against(method, template, path, other, kadr2, json=body)
    w.allow("GET", "/applications/{application_id}", f"/applications/{application}", kadr, 200)
    w.allow("PATCH", "/jobs/{job_id}", f"/jobs/{job}", kadr, 200, json={"status": "paused"})

    # webhook subscriptions are the subscribing product's
    fori_a, other, fori2 = await w.product_pair("fori-api", OTHER)
    hooked = await core.http.post(
        f"{V1}/webhooks",
        json={"org_id": org1, "url": f"{core.base_url}/healthz", "events": ["fori.job.published"]},
        headers={**fori_a, **_idem()},
    )
    hook = await _created(hooked, "id")
    for method, template, body in (
        ("PATCH", "/webhooks/{sub_id}", {"active": False}),
        ("PATCH", "/webhook-subscriptions/{sub_id}", {"active": False}),
        ("POST", "/webhooks/{sub_id}/test", None),
        ("POST", "/webhook-subscriptions/{sub_id}/test", None),
        ("POST", "/webhook-subscriptions/{sub_id}/rotate-secret", None),
        ("GET", "/webhook-subscriptions/{sub_id}/deliveries", None),
        ("DELETE", "/webhooks/{sub_id}", None),
        ("DELETE", "/webhook-subscriptions/{sub_id}", None),
    ):
        w.against(method, template, template.replace("{sub_id}", hook), other, fori2, json=body)
    w.allow(
        "PATCH",
        "/webhook-subscriptions/{sub_id}",
        f"/webhook-subscriptions/{hook}",
        fori_a,
        200,
        json={"active": False},
    )
    w.allow(
        "GET",
        "/webhook-subscriptions/{sub_id}/deliveries",
        f"/webhook-subscriptions/{hook}/deliveries",
        fori_a,
        200,
    )
    w.allow("DELETE", "/webhooks/{sub_id}", f"/webhooks/{hook}", fori_a, 204)


async def _agents(w: World) -> None:
    """Runs, approvals, memory and sandboxes (Niroo's) against Kadr and Niroo in org 2."""
    core, org1 = w.core, w.org1
    niroo, other, niroo2 = await w.product_pair("niroo-api", OTHER)
    started = await core.http.post(
        f"{V1}/agents/runs",
        json={"agent": "niroo", "subject": f"user:{w.owner1.user_id}", "tenant": org1},
        headers={**niroo, **_idem()},
    )
    run = await _created(started, "id", "run_id")
    for method, template, body, person in (
        ("GET", "/agents/runs/{run_id}", None, True),
        ("PATCH", "/agents/runs/{run_id}", {"status": "running"}, False),
        ("POST", "/agents/runs/{run_id}/cancel", None, True),
        ("POST", "/agents/runs/{run_id}/messages", {"content": "hi"}, True),
        ("GET", "/agents/runs/{run_id}/steps", None, True),
        ("GET", "/agents/runs/{run_id}/stream", None, True),
    ):
        w.against(
            method,
            template,
            template.replace("{run_id}", run),
            other,
            niroo2,
            person=person,
            json=body,
        )
    w.allow("GET", "/agents/runs/{run_id}", f"/agents/runs/{run}", niroo, 200)
    w.allow("GET", "/agents/runs/{run_id}/steps", f"/agents/runs/{run}/steps", niroo, 200)
    # an approval may name only the caller's own run: deciding it resumes that run
    w.deny(
        "POST",
        "/approvals",
        "/approvals",
        other,
        "product B naming A's run",
        json={
            "agent": "testprod.assistant",
            "subject": f"user:{w.owner1.user_id}",
            "action": "testprod.send_offer",
            "payload": {},
            "run_id": run,
        },
    )

    asked = await core.http.post(
        f"{V1}/approvals",
        json={
            "agent": "niroo",
            "subject": f"user:{w.owner1.user_id}",
            "action": "invite_batch",
            "class": "outward",
            "summary": "Invite 2 candidates",
            "payload": {"n": 2},
            "tenant": org1,
        },
        headers={**niroo, **_idem()},
    )
    approval = await _created(asked, "id")
    for method, template, body, person in (
        ("GET", "/approvals/{approval_id}", None, True),
        (
            "POST",
            "/approvals/{approval_id}/decision",
            {"decision": "approve", "decided_by": w.owner1.user_id},
            True,
        ),
        ("POST", "/approvals/{approval_id}/outcome", {"status": "executed"}, False),
        ("PUT", "/approvals/{approval_id}/outcome", {"status": "executed"}, False),
    ):
        w.against(
            method,
            template,
            template.replace("{approval_id}", approval),
            other,
            niroo2,
            person=person,
            json=body,
        )
    w.allow("GET", "/approvals/{approval_id}", f"/approvals/{approval}", niroo, 200)

    stored = await core.http.put(
        f"{V1}/agents/memory",
        json={"agent": "niroo", "tenant": org1, "key": "walk", "value": "every route"},
        headers={**niroo, **_idem()},
    )
    item = await _created(stored, "id")
    w.against(
        "DELETE", "/agents/memory/{item_id}", f"/agents/memory/{item}", other, niroo2, person=True
    )
    w.allow("DELETE", "/agents/memory/{item_id}", f"/agents/memory/{item}", niroo, 204)

    # a stopped sandbox: no container is needed for who-may-see-it, which is all that is asked
    sandbox = new_id("sbx")
    now = datetime.now(UTC)
    async with core.rt.sessionmaker() as session, session.begin():
        session.add(
            Sandbox(
                id=sandbox,
                org_id=org1,
                product="niroo",
                provider="docker",
                provider_ref=None,
                image="python:3.13-slim",
                status="stopped",
                created_by="service:niroo",
                limits={},
                expires_at=now + timedelta(hours=1),
                created_at=now,
                stopped_at=now,
            )
        )
    for method, template, body, params in (
        ("GET", "/sandboxes/{sandbox_id}", None, None),
        ("POST", "/sandboxes/{sandbox_id}/exec", {"command": "true"}, None),
        ("PUT", "/sandboxes/{sandbox_id}/files", {"path": "a.txt", "content": "x"}, None),
        ("GET", "/sandboxes/{sandbox_id}/files", None, {"path": "a.txt"}),
        ("DELETE", "/sandboxes/{sandbox_id}", None, None),
    ):
        w.against(
            method,
            template,
            template.replace("{sandbox_id}", sandbox),
            other,
            niroo2,
            person=True,
            json=body,
            params=params,
        )
    w.allow("GET", "/sandboxes/{sandbox_id}", f"/sandboxes/{sandbox}", niroo, 200)

    # prompts live under the product's own name
    spec = {
        "title": "Walk",
        "system": "You walk.",
        "user": "Walk: {{ input.text }}",
        "output_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
        "params": {"route": "fast"},
    }
    put = await core.http.put(f"{V1}/ai/prompts/niroo.walk", json=spec, headers=niroo)
    assert put.status_code == 200, put.text
    w.deny("GET", "/ai/prompts/{prompt_id:path}", "/ai/prompts/niroo.walk", other, "product B")
    w.allow("GET", "/ai/prompts/{prompt_id:path}", "/ai/prompts/niroo.walk", niroo, 200)
    w.deny(
        "POST",
        "/ai/chat/completions",
        "/ai/chat/completions",
        other,
        "product B running A's prompt",
        json={"prompt_id": "niroo.walk", "input": {"text": "x"}},
    )


async def _outreach(w: World) -> None:
    core = w.core
    ahanroba, other, ahanroba2 = await w.product_pair("ahanroba-api", OTHER)
    made = await core.http.post(
        f"{V1}/sequences",
        json={
            "ref": f"walk-{secrets.token_hex(3)}",
            "sender": {"display_name": "Walk Talent", "daily_cap": 10},
            "send_window": {"hours": "00:00-23:59", "closed_weekdays": [], "skip_holidays": False},
            "steps": [{"channel": "email", "subject": "Hi", "body": "A role?"}],
            "enrollments": [
                {"ref": "c-1", "to": {"email": f"walk.{secrets.token_hex(3)}@resana.test"}}
            ],
        },
        headers={**ahanroba, **_idem()},
    )
    sequence = await _created(made, "sequence_id", "id")
    enrollment = made.json()["enrollments"][0]["enrollment_id"]
    base = f"/sequences/{sequence}"
    for method, template, path, body in (
        ("GET", "/sequences/{sequence_id}", base, None),
        ("PATCH", "/sequences/{sequence_id}", base, {"status": "paused"}),
        (
            "POST",
            "/sequences/{sequence_id}/enrollments/{enrollment_id}/stop",
            f"{base}/enrollments/{enrollment}/stop",
            None,
        ),
        (
            "POST",
            "/sequences/{sequence_id}/enrollments/{enrollment_id}/resume",
            f"{base}/enrollments/{enrollment}/resume",
            None,
        ),
    ):
        w.against(method, template, path, other, ahanroba2, json=body)
    w.allow("GET", "/sequences/{sequence_id}", base, ahanroba, 200)
    w.allow(
        "POST",
        "/sequences/{sequence_id}/enrollments/{enrollment_id}/stop",
        f"{base}/enrollments/{enrollment}/stop",
        ahanroba,
        200,
    )

    # a contact request is decided by the person it was sent to
    talent = await sign_up(core, "Walk Talent")
    profile = await core.http.put(
        f"{V1}/me/network-profile",
        json={
            "headline": "Route walker",
            "city": "Tehran",
            "skills": ["Python"],
            "visible_fields": ["headline", "city", "skills"],
            "discoverable": True,
        },
        headers=talent.auth(),
    )
    profile_id = await _created(profile, "id")
    asked = await core.http.post(
        f"{V1}/messages",
        json={
            "channel": "resana_chat",
            "to": {"profile_id": profile_id},
            "body": "A role?",
            "ref": "walk-1",
        },
        headers={**ahanroba, **_idem()},
    )
    request = await _created(asked, "request_id")
    template = "/me/contact-requests/{request_id}/decision"
    path = f"/me/contact-requests/{request}/decision"
    w.deny("POST", template, path, w.stranger(), "another person", json={"decision": "accept"})
    w.allow("POST", template, path, talent.auth(), 200, json={"decision": "accept"})


CASES: list[Callable[..., Awaitable[None]]] = [
    _tenancy,
    _people,
    _files_and_messages,
    _agents,
    _outreach,
]


def test_exemptions_name_routes_that_take_an_id() -> None:
    stale = sorted(set(EXEMPT) - _id_routes())
    assert not stale, f"exemptions for routes that take no id (or no longer exist): {stale}"


async def test_owned_records_answer_404_to_everyone_else(core: Core, staff: Person) -> None:
    owner1 = await sign_up(core, "Walk Owner One")
    org1 = await new_org(core, owner1, f"Walk One {secrets.token_hex(3)}")
    owner2 = await sign_up(core, "Walk Owner Two")
    org2 = await new_org(core, owner2, f"Walk Two {secrets.token_hex(3)}")
    removed = await core.http.delete(f"{V1}/orgs/{org1}/products/pazira", headers=owner1.auth())
    assert removed.status_code == 204, removed.text
    solo = await sign_up(core, "Walk Solo")
    world = World(core, owner1, org1, owner2, org2, solo)
    for case in CASES:
        await case(world)
    await _grants_and_marketplace(world, staff)

    failures: list[str] = []
    for probe in world.outsiders + world.owners:
        response = await core.http.request(
            probe.route[0],
            f"{V1}{probe.path}",
            headers={**probe.headers, **_idem()},
            json=probe.json,
            params=probe.params,
        )
        ok = probe.check(response) if probe.check else response.status_code == probe.expect
        if not ok:
            failures.append(f"{probe.describe()}: {response.status_code} {response.text[:200]}")
    assert not failures, "\n".join(failures)

    # the route table itself: every route that takes an id was called by an outsider above
    missing = sorted(_id_routes() - set(EXEMPT) - {p.route for p in world.outsiders})
    assert not missing, f"routes that take an id with no ownership probe or exemption: {missing}"
