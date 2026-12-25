"""The Resana Hire Stack end to end: one hire crosses every product boundary.

    python tests/e2e/journey.py      (on a running stack: bin/resana-hire up, OPENROUTER_API_KEY)

1. Negar signs in once through Keycloak (Resana SSO) and Resana Core; Core creates her company
   from the Keycloak organization.
2. Kadr drafts a job ad from a Persian brief with AI (Core AI -> LiteLLM -> OpenRouter) and
   opens it.
3. Ahanroba, a partner product, hands a person from its talent pool to that job with a shared-Core
   service token limited to kadr.transfers:write.
4. Kadr records the hire; the kadr.candidate.hired event reaches Pazira over Redpanda, and Pazira
   reads the hand-over package through Core's product gateway, which calls Kadr with a short-lived
   token scoped to kadr.handoffs:read. The new hire waits in Pazira's confirmation queue.
5. HR confirms the draft in Pazira and writes the company handbook; Pazira indexes it in Core's
   vector store (Qdrant, multilingual embeddings through LiteLLM), drafts a Persian welcome kit
   with Core's AI, and answers a new hire's English question from a Persian handbook article.

Every step prints what crossed which boundary; the script exits non-zero at the first broken link.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
CORE = os.environ.get("RESANA_CORE_URL", "http://core.localhost:8080")
KADR = os.environ.get("KADR_API_URL", "http://kadr-api.localhost:8100")
PAZIRA = os.environ.get("PAZIRA_API_URL", "http://pazira-api.localhost:8200")
NODE = os.environ.get("NODE", "node")
PASSWORD = os.environ.get("RESANA_DEMO_PASSWORD", "Resana-Demo-2026!")
RUN = uuid.uuid4().hex[:6]

KADR_SCOPES = (
    "openid profile kadr.jobs:read kadr.jobs:write kadr.publications:write "
    "kadr.applications:read kadr.applications:write kadr.candidates:read kadr.candidates:write"
)
PAZIRA_SCOPES = (
    "openid profile pazira.new_hires:read pazira.new_hires:write pazira.templates:read "
    "pazira.tasks:read pazira.settings:read pazira.settings:write"
)
BRIEF_FA = """ما در دیجی‌نو به یک توسعه‌دهنده‌ی بک‌اند نیاز داریم.
طراحی و توسعه‌ی سرویس‌های Python با FastAPI و PostgreSQL
نگهداری زیرساخت Docker و Kubernetes
حداقل ۳ سال سابقه‌ی کار
کار حضوری در تهران"""


def step(title: str) -> None:
    print(f"\n\033[1m▶ {title}\033[0m", flush=True)


def ok(message: str) -> None:
    print(f"  ✓ {message}", flush=True)


def fail(message: str, response: httpx.Response | None = None) -> None:
    detail = f" — {response.status_code} {response.text[:600]}" if response is not None else ""
    print(f"  ✗ {message}{detail}", flush=True)
    sys.exit(1)


def expect(response: httpx.Response, *codes: int, what: str) -> dict[str, Any]:
    if response.status_code not in codes:
        fail(what, response)
    return response.json() if response.content else {}


def claims(token: str) -> dict[str, Any]:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


async def _node(*args: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        NODE, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=180)
    return proc.returncode or 0, out.decode(), err.decode()


def sign_in(client_id: str, redirect: str, scopes: str, email: str) -> str:
    args = (client_id, f"{client_id}-dev-secret", redirect, scopes, email, PASSWORD)
    code, out, err = asyncio.run(_node(str(HERE / "sso_login.cjs"), *args))
    if code != 0:
        # the first sign-in after Core starts can outlast the page timeout; try once more
        code, out, err = asyncio.run(_node(str(HERE / "sso_login.cjs"), *args))
    if code != 0:
        fail(f"SSO sign-in for {client_id}: {err.strip()[-600:]}")
    return str(json.loads(out)["access_token"])


def service_token(client_id: str, scope: str) -> str:
    res = httpx.post(
        f"{CORE}/oauth/token",
        data={"grant_type": "client_credentials", "scope": scope},
        auth=(client_id, f"{client_id}-dev-secret"),
        timeout=30,
    )
    return str(expect(res, 200, what=f"service token for {client_id}")["access_token"])


def wait_for(what: str, probe: Any, timeout: float = 90.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(2)
    fail(f"timed out waiting for {what}")
    return None


def main() -> None:
    step("1 · Sign in once: Keycloak (Resana SSO) → Resana Core → Kadr")
    kadr_token = sign_in(
        "kadr-web",
        "http://kadr.localhost:3100/api/auth/callback",
        KADR_SCOPES,
        "negar@diginow.example",
    )
    who = claims(kadr_token)
    org = who["orgs"][0]
    ok(f"negar is {who['sub']} in {org} (organization synced from Keycloak); aud={who['aud']}")
    kadr = httpx.Client(
        base_url=KADR,
        headers={"Authorization": f"Bearer {kadr_token}", "X-Resana-Org": org},
        timeout=180,
    )

    step("2 · Kadr drafts the job ad with AI (Core AI → LiteLLM → OpenRouter) and opens the job")
    job = expect(
        kadr.post(
            "/v1/jobs",
            json={
                "title": f"Backend developer {RUN}",
                "raw_text": BRIEF_FA,
                "city": "Tehran",
                "remote_type": "onsite",
            },
        ),
        201,
        what="create job",
    )
    draft = expect(
        kadr.post(f"/v1/jobs/{job['id']}/ai-draft", json={"languages": ["en", "fa"]}),
        200,
        what="AI job draft",
    )
    if not draft.get("available"):
        fail(f"AI draft unavailable: {json.dumps(draft)[:400]}")
    criteria = draft.get("suggested_criteria") or []
    ok(
        f"AI wrote {len(draft.get('description_en') or '')} chars of ad copy and "
        f"{len(criteria)} criteria, e.g. {criteria[0]['text'] if criteria else '—'!r}"
    )
    job = expect(kadr.get(f"/v1/jobs/{job['id']}"), 200, what="read job")
    expect(
        kadr.patch(
            f"/v1/jobs/{job['id']}",
            json={
                "description_en": draft["description_en"],
                "criteria": criteria[:4],
                "knockouts": draft.get("suggested_knockouts", [])[:1],
            },
            headers={"If-Match": f'"{job["version"]}"'},
        ),
        200,
        what="apply AI draft",
    )
    expect(kadr.post(f"/v1/jobs/{job['id']}/criteria/confirm"), 200, what="confirm criteria")
    published = kadr.post(
        f"/v1/jobs/{job['id']}/publications", json={"channels": [{"channel": "careers"}]}
    )
    if published.status_code == 402:
        leftovers = kadr.get("/v1/jobs", params={"status": "open"}).json().get("items", [])
        for leftover in leftovers:
            if leftover["title"].startswith("Backend developer ") and leftover["id"] != job["id"]:
                kadr.post(f"/v1/jobs/{leftover['id']}/close", json={"reason": "cancelled"})
                ok(f"closed {leftover['id']}, left open by an interrupted earlier run")
        published = kadr.post(
            f"/v1/jobs/{job['id']}/publications", json={"channels": [{"channel": "careers"}]}
        )
    expect(published, 201, what="publish job (the free plan allows one active job)")
    ok(f"job {job['id']} is open on the careers site")

    step("3 · Ahanroba hands a person from its talent pool to Kadr (partner token, one scope)")
    partner = service_token("ahanroba-api", "kadr.transfers:write")
    ok(f"Core issued ahanroba-api a token with scope {claims(partner)['scope']!r}")
    transfer = expect(
        httpx.post(
            f"{KADR}/v1/transfers",
            headers={"Authorization": f"Bearer {partner}", "X-Resana-Org": org},
            json={
                "job_id": job["id"],
                "candidate": {
                    "name": f"Shirin Rahmani {RUN}",
                    "email": f"shirin.{RUN}@example.com",
                    "phone": f"+98912{int(RUN, 16) % 10_000_000:07d}",
                    "city": "Tehran",
                    "headline": "Senior Python developer · FastAPI, PostgreSQL, Kubernetes",
                },
                "source": {"product": "ahanroba", "ref": f"tal_{RUN}"},
                "consent_basis": "candidate_opt_in",
            },
            timeout=60,
        ),
        201,
        what="transfer to Kadr",
    )
    app_id = transfer["application_id"]
    ok(f"Kadr application {app_id} (duplicate={transfer['duplicate']})")
    denied = httpx.post(
        f"{KADR}/v1/jobs",
        headers={"Authorization": f"Bearer {partner}", "X-Resana-Org": org},
        json={"title": "nope"},
        timeout=30,
    )
    if denied.status_code not in (401, 403):
        fail("a partner token must not reach Kadr's own API", denied)
    ok(f"the same token is refused elsewhere in Kadr ({denied.status_code})")

    step("4 · Kadr records the hire → kadr.candidate.hired → Pazira, via Core's product gateway")
    start = (datetime.now(UTC).date() + timedelta(days=14)).isoformat()
    expect(
        kadr.post(f"/v1/applications/{app_id}/hire", json={"start_date": start}),
        200,
        what="record hire",
    )
    ok(f"hired, starting {start}")
    pazira_token = sign_in(
        "pazira-web",
        "http://pazira.localhost:3200/api/auth/callback",
        PAZIRA_SCOPES,
        "negar@diginow.example",
    )
    pazira = httpx.Client(
        base_url=PAZIRA,
        headers={"Authorization": f"Bearer {pazira_token}", "X-Resana-Org": org},
        timeout=120,
    )

    def drafted() -> dict[str, Any] | None:
        res = pazira.get("/v1/new-hires", params={"status": "draft"})
        if res.status_code != 200:
            fail("list Pazira drafts", res)
        for item in res.json().get("items", []):
            ref = item.get("source_ref") or {}
            if ref.get("product") == "kadr" and ref.get("ref_id") == app_id:
                return dict(item)
        return None

    hire = wait_for("Pazira's draft from Kadr", drafted)
    if hire.get("start_date") != start:
        fail(f"the hand-over lost the start date: {hire.get('start_date')} != {start}")
    ok(
        f"Pazira draft {hire['id']} for {hire.get('name_fa') or hire.get('name')} "
        f"({hire.get('position_title') or hire.get('role_title')}), start {hire.get('start_date')}"
    )

    step("5 · Pazira: confirm the draft, write the handbook, AI welcome kit, grounded answers")
    confirmed = expect(
        pazira.post(f"/v1/new-hires/{hire['id']}/confirm", json={}), 200, what="confirm draft"
    )
    if confirmed.get("needs_review"):
        fail("the draft still needs review after HR confirmed it")
    ok(f"HR confirmed the draft (status {confirmed['status']}, needs_review=False)")
    handbook = {
        "parking": (
            "پارکینگ و رفت‌وآمد",
            "پارکینگ کارکنان در زیرزمین ساختمان ونک است. کارت پارکینگ را روز اول از پذیرش "
            "بگیرید. سرویس رفت‌وآمد ساعت ۸:۱۰ از ایستگاه مترو تجریش حرکت می‌کند.",
        ),
        "first-day": (
            "Your first day",
            "Come to the 5th floor at 9:00. IT hands over your laptop and accounts; "
            "bring your national ID card for the equipment form.",
        ),
    }
    for article_id, (title, body) in handbook.items():
        saved = expect(
            pazira.put(f"/v1/knowledge/{article_id}", json={"title": title, "body": body}),
            200,
            what="handbook",
        )
        if not saved.get("indexed"):
            fail(f"handbook article {article_id} was not indexed in Core's vector store")
    ok("handbook indexed in Core's vector store")
    kit = expect(pazira.post(f"/v1/new-hires/{hire['id']}/welcome-kit"), 200, what="welcome kit")
    if not kit["ai"]:
        fail("the welcome kit fell back to the template: no model answered")
    ok(f"AI welcome kit: {kit['message_fa'][:90]!r}… with {len(kit['first_week'])} days planned")
    pazira_svc = service_token("pazira", "platform")
    core = httpx.Client(
        base_url=f"{CORE}/platform/v1",
        timeout=120,
        headers={"Authorization": f"Bearer {pazira_svc}", "X-Resana-Org": org},
    )
    question = "Where do I park my car, and is there a shuttle?"
    hits = expect(
        core.post("/vectors/handbook/search", json={"query": question, "limit": 2}),
        200,
        what="semantic search",
    )["hits"]
    if not hits or hits[0]["doc_id"] != "parking":
        fail(f"semantic search missed the Persian parking article: {hits}")
    ok(f"English question → Persian article (score {hits[0]['score']}, {hits[0]['doc_id']})")
    answer = expect(
        core.post(
            "/ai/chat/completions",
            json={
                "prompt_id": "prompts/pazira/handbook_answer",
                "locale": "en",
                "input": {
                    "question": question,
                    "company": "DigiNow",
                    "passages": [{"title": h["title"], "text": h["text"]} for h in hits],
                },
            },
        ),
        200,
        what="grounded answer",
    )
    ok(f"grounded answer ({answer['model_version']}): {answer['output']['answer'][:160]!r}")

    step("6 · Done: SSO, AI gateway, vectors, partner scopes, Kafka events and the gateway held")
    print(
        json.dumps(
            {"org": org, "job": job["id"], "application": app_id, "pazira_new_hire": hire["id"]},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
