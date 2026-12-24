"""Smoke test of a running Core stack (scripts/smoke.sh starts one with compose).

Everything goes through the published ports, the way a product reaches Core: the worker in its own
container mails the sign-up code, the relay puts events on Redpanda and files land in MinIO. One
test also starts a product process in a container on the stack's network (CORE_SMOKE_NETWORK), the
way Moaref's server runs next to Core. Skipped unless CORE_SMOKE_URL names the stack.
"""

import asyncio
import hashlib
import json
import os
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from aiokafka import AIOKafkaConsumer
from harness import Mailpit, Person, new_org, sign_up

URL = os.environ.get("CORE_SMOKE_URL", "")
MAILPIT = os.environ.get("CORE_SMOKE_MAILPIT", "")
KAFKA = os.environ.get("CORE_SMOKE_KAFKA", "")
NETWORK = os.environ.get("CORE_SMOKE_NETWORK", "")  # the compose network Core's containers share
PRODUCT_IMAGE = os.environ.get("CORE_SMOKE_PRODUCT_IMAGE", "docker.io/library/python:3.13-slim")

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.anyio,
    pytest.mark.skipif(not URL, reason="set CORE_SMOKE_URL (scripts/smoke.sh does)"),
]


@dataclass
class Stack:
    """What harness.sign_up needs from Core; the worker container delivers the mail."""

    base_url: str
    http: httpx.AsyncClient
    mailpit: Mailpit
    tokens: dict[str, str] = field(default_factory=dict)

    async def deliver_mail(self) -> None:
        return None

    async def service_token(self, client_id: str, scope: str = "platform") -> str:
        response = await self.http.post(
            "/oauth/token",
            data={"grant_type": "client_credentials", "scope": scope},
            auth=(client_id, f"{client_id}-dev-secret"),
        )
        assert response.status_code == 200, response.text
        return str(response.json()["access_token"])


@pytest.fixture
async def stack() -> AsyncIterator[Stack]:
    async with httpx.AsyncClient(base_url=URL, timeout=30) as http:
        yield Stack(URL, http, Mailpit("", 0, MAILPIT))


async def _event(topic: str, kind: str, match: dict[str, Any]) -> dict[str, Any]:
    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=KAFKA,
        group_id=f"smoke-{secrets.token_hex(4)}",
        auto_offset_reset="earliest",
        enable_auto_commit=False,
    )
    await consumer.start()
    try:
        async with asyncio.timeout(60):
            async for record in consumer:
                event = json.loads(record.value or b"{}")
                data = event.get("data") or {}
                if event.get("type") == kind and all(data.get(k) == v for k, v in match.items()):
                    return dict(event)
    finally:
        await consumer.stop()
    raise AssertionError(f"no {kind} on {topic}")


async def test_a_product_signs_people_in_and_uses_the_platform(stack: Stack) -> None:
    ready = await stack.http.get("/readyz")
    assert ready.status_code == 200, ready.text
    discovery = (await stack.http.get("/.well-known/openid-configuration")).json()
    assert discovery["issuer"] == URL
    keys = (await stack.http.get(discovery["jwks_uri"].removeprefix(URL))).json()["keys"]
    assert keys

    person: Person = await sign_up(stack, "Smoke Tester")
    org = await new_org(stack, person, f"Smoke {secrets.token_hex(2)}")
    created = await _event("core.org", "core.org.created", {"org_id": org})
    assert created["source"]

    fori = {
        "Authorization": f"Bearer {await stack.service_token('fori-api')}",
        "X-Resana-Org": org,
    }
    body = f"smoke {secrets.token_hex(512)}\n".encode()
    stored = await stack.http.post(
        "/platform/v1/files",
        files={"file": ("smoke.txt", body, "text/plain")},
        data={"purpose": "smoke"},
        headers=fori,
    )
    assert stored.status_code == 201, stored.text
    back = await stack.http.get(
        f"/platform/v1/files/{stored.json()['file_id']}/content", headers=fori
    )
    assert back.status_code == 200, back.text[:300]
    assert back.content == body

    await person.browser.aclose()


# A product's server on the compose network: it gets its own service token from Core at
# http://core:8080, asks for a file link with for=service and downloads through it. It also tries
# the browser link, on CORE_PUBLIC_URL (the host's published port), which it cannot reach.
PRODUCT_PROCESS = """
import base64, hashlib, json, os, urllib.error, urllib.parse, urllib.request

fetch = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
core = "http://core:8080"
basic = base64.b64encode(f"{os.environ['CLIENT_ID']}:{os.environ['CLIENT_SECRET']}".encode())
form = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": "platform"})
asked = urllib.request.Request(
    core + "/oauth/token", form.encode(), {"Authorization": "Basic " + basic.decode()}
)
token = json.load(fetch(asked, timeout=30))["access_token"]


def link(audience):
    url = f"{core}/platform/v1/files/{os.environ['FILE_ID']}/url?for={audience}"
    headers = {"Authorization": "Bearer " + token, "X-Resana-Org": os.environ["ORG_ID"]}
    return json.load(fetch(urllib.request.Request(url, headers=headers), timeout=30))["url"]


service = link("service")
body = fetch(service, timeout=30).read()
try:
    fetch(link("browser"), timeout=10).read()
    browser = "reached"
except OSError as exc:
    browser = type(exc).__name__
print(json.dumps({"url": service, "sha256": hashlib.sha256(body).hexdigest(), "browser": browser}))
"""


@pytest.mark.skipif(not NETWORK, reason="set CORE_SMOKE_NETWORK (scripts/smoke.sh does)")
async def test_a_product_container_downloads_through_a_service_link(stack: Stack) -> None:
    person: Person = await sign_up(stack, "Smoke Product")
    org = await new_org(stack, person, f"Smoke Files {secrets.token_hex(2)}")
    fori = {
        "Authorization": f"Bearer {await stack.service_token('fori-api')}",
        "X-Resana-Org": org,
    }
    # Excel's 1256 CSV: code page 1256 has no Persian yeh, so it carries the Arabic one
    body = "کد پرسنلي,نام\r\n1001,علي\r\n".encode("cp1256")
    ticket = await stack.http.post(
        "/platform/v1/files",
        json={"filename": "staff.csv", "content_type": "text/csv", "size": len(body)},
        headers=fori,
    )
    assert ticket.status_code == 201, ticket.text
    assert ticket.json()["upload_url"].startswith(
        f"{URL}/"
    )  # this test runs on the host, as a browser
    async with httpx.AsyncClient(timeout=30) as raw:
        put = await raw.put(ticket.json()["upload_url"], content=body)
    assert put.status_code == 204, put.text

    process = await asyncio.create_subprocess_exec(
        "docker",
        "run",
        "--rm",
        "--network",
        NETWORK,
        "-e",
        f"FILE_ID={ticket.json()['file_id']}",
        "-e",
        f"ORG_ID={org}",
        "-e",
        "CLIENT_ID=fori-api",
        "-e",
        "CLIENT_SECRET=fori-api-dev-secret",
        PRODUCT_IMAGE,
        "python",
        "-c",
        PRODUCT_PROCESS,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(process.communicate(), timeout=300)
    assert process.returncode == 0, err.decode()[-2000:]
    seen = json.loads(out.decode().strip().splitlines()[-1])
    assert seen["url"].startswith(f"http://core:8080/platform/v1/files/{ticket.json()['file_id']}/")
    assert seen["sha256"] == hashlib.sha256(body).hexdigest()  # byte for byte, still Windows-1256
    assert seen["browser"] != "reached"  # CORE_PUBLIC_URL is the host's port, not the container's

    await person.browser.aclose()
