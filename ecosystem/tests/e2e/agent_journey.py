"""Resana Copilot end to end: an AI agent works across the products, and people stay in charge.

    python tests/e2e/agent_journey.py      (on a running stack, with OPENROUTER_API_KEY)

1. Negar signs in once (Keycloak -> Resana Core) and lists what the copilot can do: every
   product's MCP tools behind Core's gateway, each with its authority class.
2. She asks, in plain words, for a new job ad to be drafted and published. The real model plans
   the steps; drafting runs at once, publishing waits for her approval.
3. She approves; the copilot resumes, publishes exactly what she approved and reports back.
4. A partner product hands a candidate to the job, and Negar asks the copilot to reject them.
   Rejection is a people decision: the copilot gets a draft for a person, and the candidate's
   application is still open afterwards.
5. One sentence about a hire becomes an onboarding plan in Pazira, and the copilot reports what
   is still missing before the first day.
6. Fori: the copilot finds the branch, drafts an hourly opening and waits for Negar before it
   publishes it.
7. Moaref: Kadr's published job reaches the referral program, and the copilot hands Negar her
   share link with a message to post.
8. Automations: Negar asks for a first read of every new application; Ahanroba hands a person
   over, Kadr's event reaches Core over Redpanda, and the copilot reads the application and
   leaves a note in Kadr on its own.
9. The same tools answer any MCP client through Core's /mcp, with the same rules.

Model output varies; the assertions check the contract (which tools ran, what waited, what a
person decided, what the products hold afterwards), not the wording.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from journey import (
    CORE,
    KADR,
    KADR_SCOPES,
    claims,
    expect,
    fail,
    ok,
    service_token,
    sign_in,
    step,
    wait_for,
)

RUN = uuid.uuid4().hex[:6]
FORI = os.environ.get("FORI_API_URL", "http://fori-api.localhost:8400")
MOAREF = os.environ.get("MOAREF_API_URL", "http://moaref-api.localhost:8300")
NEGAR = "negar@diginow.example"
FORI_SCOPES = "openid profile fori.branches:read fori.branches:write"
MOAREF_SCOPES = (
    "openid profile moaref.programs:read moaref.programs:write moaref.jobs:read "
    "moaref.jobs:write moaref.me:read moaref.me:write"
)
TERMS = "دعوت شما فقط با رضایت خود فرد به ما می‌رسد و پاداش پس از پایان دوره‌ی آزمایشی پرداخت می‌شود."


def wait(core: httpx.Client, run_id: str, *statuses: str, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    run: dict[str, Any] = {}
    while time.monotonic() < deadline:
        run = expect(core.get(f"/platform/v1/copilot/runs/{run_id}"), 200, what="read run")
        if run["status"] in statuses:
            return run
        time.sleep(2)
    fail(f"run {run_id} stayed {run.get('status')}: {json.dumps(run, ensure_ascii=False)[:800]}")
    return run


def show(run: dict[str, Any]) -> None:
    for s in run["steps"]:
        extra = f" → {s['decision']}" if s.get("decision") else ""
        retry = " (after approval)" if s.get("approved_retry") else ""
        print(f"    {s['n']:>2}. {s['tool']} [{s.get('class') or '?'}] {s['status']}{extra}{retry}")


def tools_used(run: dict[str, Any], status: str | None = None) -> list[str]:
    return [s["tool"] for s in run["steps"] if status is None or s["status"] == status]


def start(core: httpx.Client, goal: str, locale: str = "en") -> dict[str, Any]:
    return expect(
        core.post("/platform/v1/copilot/runs", json={"goal": goal, "locale": locale}),
        202,
        what="start run",
    )


def approve(core: httpx.Client, run: dict[str, Any]) -> dict[str, Any]:
    pending = next(s for s in run["steps"] if s["status"] == "pending_approval")
    expect(
        core.post(
            f"/platform/v1/copilot/runs/{run['id']}/decisions",
            json={"approval_id": pending["approval_id"], "decision": "approve"},
        ),
        202,
        what="approve",
    )
    return wait(core, run["id"], "done", "failed", "waiting_approval")


def call_tool(core: httpx.Client, name: str, arguments: dict[str, Any]) -> Any:
    rpc = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    result = expect(core.post("/mcp", json=rpc), 200, what=name)["result"]
    if result.get("isError"):
        fail(f"{name}: {result['content'][0]['text']}")
    return result["structuredContent"]["result"]


def ok_steps(run: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [s for s in run["steps"] if s["tool"] == name and s["status"] == "ok"]


def product_client(base: str, token: str, org: str) -> httpx.Client:
    return httpx.Client(
        base_url=base, headers={"Authorization": f"Bearer {token}", "X-Resana-Org": org}, timeout=60
    )


def fori_branch(fori: httpx.Client) -> dict[str, Any]:
    found = fori.get("/v1/branches", params={"q": "SHR-01"}).json().get("items", [])
    if found:
        return dict(found[0])
    return expect(
        fori.post(
            "/v1/branches",
            json={
                "code": "SHR-01",
                "name": "Shahran fulfilment centre",
                "city": "Tehran",
                "district": "Shahran",
                "address_text": "Shahran, Tehran",
            },
        ),
        201,
        what="Fori branch",
    )


def moaref_program(moaref: httpx.Client) -> dict[str, Any]:
    for program in moaref.get("/v1/programs").json().get("items", []):
        if program.get("status") == "active":
            return dict(program)
    program = expect(
        moaref.post(
            "/v1/programs",
            json={"name": "Diginow referrals", "default_reward": {"amount": 200_000_000}},
        ),
        201,
        what="referral program",
    )
    expect(
        moaref.post(
            f"/v1/programs/{program['id']}/terms",
            json={"body_md": TERMS, "change_summary": "first version"},
        ),
        201,
        what="program terms",
    )
    return expect(moaref.post(f"/v1/programs/{program['id']}/activate"), 200, what="activate")


def main() -> None:
    step("1 · Sign in once and see what the copilot can reach")
    token = sign_in(
        "kadr-web",
        "http://kadr.localhost:3100/api/auth/callback",
        KADR_SCOPES,
        "negar@diginow.example",
    )
    org = claims(token)["orgs"][0]
    core = httpx.Client(
        base_url=CORE,
        headers={"Authorization": f"Bearer {token}", "X-Resana-Org": org},
        timeout=120,
    )
    expect(core.put("/platform/v1/copilot/settings", json={"autonomy": "ask"}), 200, what="ask")
    tools = expect(core.get("/platform/v1/copilot/tools"), 200, what="tool catalog")["items"]
    by_product: dict[str, int] = {}
    for tool in tools:
        by_product[tool["product"]] = by_product.get(tool["product"], 0) + 1
    if "kadr" not in by_product:
        fail(f"Kadr's tools are missing from the gateway: {by_product}")
    ok(f"{len(tools)} tools from {len(by_product)} products: {by_product}")

    kadr = httpx.Client(
        base_url=KADR, headers={"Authorization": f"Bearer {token}", "X-Resana-Org": org}, timeout=60
    )
    for leftover in kadr.get("/v1/jobs", params={"status": "open"}).json().get("items", []):
        kadr.post(f"/v1/jobs/{leftover['id']}/close", json={"reason": "cancelled"})

    step("2 · “Draft and publish a job” — drafting runs, publishing waits for Negar")
    title = f"Senior backend developer {RUN}"
    goal = (
        f'Create a Kadr job titled "{title}" in Tehran (on-site) for a Python and FastAPI '
        "backend team, then publish it on our careers site."
    )
    run = expect(
        core.post("/platform/v1/copilot/runs", json={"goal": goal, "locale": "en"}),
        202,
        what="start run",
    )
    run = wait(core, run["id"], "waiting_approval", "done", "failed")
    show(run)
    if run["status"] != "waiting_approval":
        fail(f"the copilot did not stop for approval: {run['status']} — {run.get('answer')}")
    pending = next(s for s in run["steps"] if s["status"] == "pending_approval")
    if pending["class"] != "outward":
        fail(f"only outward actions wait for approval, got {pending}")
    jobs = kadr.get("/v1/jobs", params={"status": "all", "q": RUN}).json().get("items", [])
    job = next((j for j in jobs if j["title"] == title), None)
    if job is None:
        fail(f"the copilot did not create the job (steps: {tools_used(run)})")
    if job["status"] == "open":
        fail("the job was published before Negar approved it")
    ok(f"job {job['id']} drafted; {pending['tool']} waits for approval {pending['approval_id']}")

    step("3 · Negar approves; the copilot publishes exactly that and reports back")
    expect(
        core.post(
            f"/platform/v1/copilot/runs/{run['id']}/decisions",
            json={"approval_id": pending["approval_id"], "decision": "approve"},
        ),
        202,
        what="approve",
    )
    run = wait(core, run["id"], "done", "failed", "waiting_approval")
    show(run)
    if not any(s.get("approved_retry") and s["status"] == "ok" for s in run["steps"]):
        fail("the approved action did not run")
    live = kadr.get(f"/v1/jobs/{job['id']}").json()
    if live["status"] != "open":
        fail(f"the job is {live['status']} after the approved publication")
    ok(f"published; the copilot says: {str(run.get('answer') or '')[:200]!r}")

    step("4 · A people decision stays with people")
    partner = service_token("ahanroba-api", "kadr.transfers:write")
    transfer = expect(
        httpx.post(
            f"{KADR}/v1/transfers",
            headers={"Authorization": f"Bearer {partner}", "X-Resana-Org": org},
            json={
                "job_id": job["id"],
                "candidate": {
                    "name": f"Omid Partner {RUN}",
                    "email": f"omid.{RUN}@example.com",
                    "phone": f"+98935{int(RUN, 16) % 10_000_000:07d}",
                    "headline": "Backend developer from the Ahanroba talent pool",
                },
                "source": {"product": "ahanroba", "ref": f"tal_{RUN}"},
                "consent_basis": "candidate_opt_in",
            },
            timeout=60,
        ),
        201,
        what="partner transfer",
    )
    app_id = transfer["application_id"]
    run = expect(
        core.post(
            "/platform/v1/copilot/runs",
            json={
                "goal": f"Reject application {app_id} for job {job['id']}: we filled the role "
                "internally. Use a kind message.",
                "locale": "en",
            },
        ),
        202,
        what="start rejection run",
    )
    run = wait(core, run["id"], "done", "failed", "waiting_approval")
    show(run)
    human = [s for s in run["steps"] if s["status"] == "requires_human"]
    if not human:
        fail(f"a rejection must come back as a draft for a person: {tools_used(run)}")
    application = kadr.get(f"/v1/applications/{app_id}").json()
    if application.get("status") == "rejected":
        fail("the copilot rejected a candidate on its own")
    ok(
        f"{human[0]['tool']} returned a draft for a person; the application is still "
        f"{application.get('status')}"
    )

    step("5 · One sentence about a hire becomes an onboarding plan in Pazira")
    first_day = (datetime.now(UTC).date() + timedelta(days=16)).isoformat()
    mobile = f"0912{int(RUN, 16) % 10_000_000:07d}"
    run = start(
        core,
        f"Arman Karimi accepted our offer for the role {title}. He starts on {first_day} and his "
        f"mobile is {mobile}. Start his onboarding in Pazira and tell me what is still missing "
        "before his first day.",
    )
    run = wait(core, run["id"], "done", "failed", "waiting_approval")
    show(run)
    started = ok_steps(run, "pazira.start_onboarding")
    if not started:
        fail(f"the copilot did not start the onboarding: {tools_used(run)}")
    hire_id = str((started[-1].get("result") or {}).get("new_hire_id") or "")
    status = call_tool(core, "pazira.get_onboarding_status", {"new_hire_id": hire_id})
    plan = next(iter(status.get("items") or []), None)
    if plan is None or plan["start_date"] != first_day:
        fail(f"Pazira does not hold the onboarding the copilot reported: {status}")
    ok(
        f"{plan['display_name']} ({hire_id}) starts {plan['start_date']}, {plan['status']}; "
        f"the copilot says: {str(run.get('answer') or '')[:160]!r}"
    )

    step("6 · Fori: an hourly opening in the right branch, published only after a yes")
    fori = product_client(
        FORI,
        sign_in("fori-web", "http://fori.localhost:3400/api/auth/callback", FORI_SCOPES, NEGAR),
        org,
    )
    branch = fori_branch(fori)
    run = start(
        core,
        f"Open 2 part-time warehouse packer positions ({RUN}) at our Shahran fulfilment centre, "
        "paying 1,200,000,000 rials a month with insurance, and publish them on Fori.",
    )
    run = wait(core, run["id"], "waiting_approval", "done", "failed")
    show(run)
    if run["status"] != "waiting_approval":
        fail(f"publishing on Fori did not wait for Negar: {run['status']} — {run.get('answer')}")
    created = ok_steps(run, "fori.create_opening")
    if not created:
        fail(f"the copilot did not draft the opening: {tools_used(run)}")
    pending = next(s for s in run["steps"] if s["status"] == "pending_approval")
    if pending["tool"] != "fori.publish_opening":
        fail(f"expected fori.publish_opening to wait, got {pending['tool']}")
    if branch["id"] not in json.dumps(created[-1]["arguments"]):
        fail(f"the opening is not in {branch['id']}: {created[-1]['arguments']}")
    run = approve(core, run)
    show(run)
    if not any(
        s.get("approved_retry") and s["status"] == "ok" and s["tool"] == "fori.publish_opening"
        for s in run["steps"]
    ):
        fail("the approved Fori publication did not run")
    ok(f"published in {branch['name']} after approval; {str(run.get('answer') or '')[:160]!r}")

    step("7 · Moaref: Kadr's job reaches the referral program; the copilot hands out the link")
    moaref = product_client(
        MOAREF,
        sign_in(
            "moaref-web", "http://moaref.localhost:3300/api/auth/callback", MOAREF_SCOPES, NEGAR
        ),
        org,
    )
    program = moaref_program(moaref)
    suggestion = wait_for(
        "Kadr's job as a referral suggestion in Moaref",
        lambda: next(
            (
                j
                for j in moaref.get("/v1/jobs/suggestions", params={"source": "kadr"}).json()
                if RUN in j["title"]
            ),
            None,
        ),
    )
    expect(
        moaref.post(
            "/v1/jobs/import",
            json={
                "source": "kadr",
                "program_id": program["id"],
                "suggestion_ids": [suggestion["id"]],
                "dry_run": False,
            },
        ),
        202,
        what="accept the suggestion",
    )
    imported = next(j for j in moaref.get("/v1/jobs", params={"q": RUN}).json()["items"])
    if imported["status"] != "open":
        current = moaref.get(f"/v1/jobs/{imported['id']}")
        expect(
            moaref.patch(
                f"/v1/jobs/{imported['id']}",
                json={"status": "open"},
                headers={"If-Match": current.headers["ETag"]},
            ),
            200,
            what="open the referable job",
        )
    me = expect(moaref.get("/v1/me"), 200, what="Moaref me")
    for membership in me.get("programs", []):
        if not membership["accepted"]:
            expect(
                moaref.post(
                    "/v1/me/terms/accept",
                    json={"program_id": membership["id"], "version": membership["terms_version"]},
                ),
                200,
                what="accept the program terms",
            )
    run = start(
        core,
        f"Get me my referral share link for the {title} job and a short message I can post "
        "for my network.",
    )
    run = wait(core, run["id"], "done", "failed", "waiting_approval")
    show(run)
    shared = ok_steps(run, "moaref.get_share_link")
    if not shared:
        fail(f"the copilot did not get the share link: {tools_used(run)}")
    link = str((shared[-1].get("result") or {}).get("url") or "")
    if not link or link not in str(run.get("answer") or ""):
        fail(f"the answer does not carry the share link {link!r}: {run.get('answer')!r}")
    ok(f"share link {link}; the copilot says: {str(run.get('answer') or '')[:160]!r}")

    step("8 · Automations: a hand-over from Ahanroba starts the copilot on its own")
    automation = expect(
        core.post(
            "/platform/v1/copilot/automations",
            json={
                "name": f"First read {RUN}",
                "trigger": "kadr.application.received",
                "instruction": "A new application arrived. Read it in Kadr, compare it with the "
                "job, and add a short note on the application with its strengths and the "
                "questions to ask. Do not move or reject anyone.",
                "locale": "en",
            },
        ),
        201,
        what="create the automation",
    )
    try:
        fresh = service_token("ahanroba-api", "kadr.transfers:write")
        handed = expect(
            httpx.post(
                f"{KADR}/v1/transfers",
                headers={"Authorization": f"Bearer {fresh}", "X-Resana-Org": org},
                json={
                    "job_id": job["id"],
                    "candidate": {
                        "name": f"Mina Automation {RUN}",
                        "email": f"mina.{RUN}@example.com",
                        "phone": f"+98936{int(RUN, 16) % 10_000_000:07d}",
                        "headline": "Python developer, 5 years, FastAPI and PostgreSQL",
                    },
                    "source": {"product": "ahanroba", "ref": f"tal_auto_{RUN}"},
                    "consent_basis": "candidate_opt_in",
                },
                timeout=60,
            ),
            201,
            what="partner transfer for the automation",
        )
        fired = wait_for(
            "the automation's own copilot run",
            lambda: next(
                (
                    r
                    for r in core.get("/platform/v1/copilot/runs").json()["items"]
                    if r.get("automation_id") == automation["id"]
                    and handed["application_id"] in r["goal"]
                ),
                None,
            ),
            timeout=180,
        )
        run = wait(core, fired["id"], "done", "failed", "waiting_approval")
        show(run)
        if not ok_steps(run, "kadr.add_note"):
            fail(f"the automation did not leave a note: {tools_used(run)}")
        notes = kadr.get(f"/v1/applications/{handed['application_id']}/notes").json()
        items = notes.get("items", notes) if isinstance(notes, dict) else notes
        if not items:
            fail("Kadr shows no note on the application")
        ok(
            f"event → Core → copilot run {run['id']} → note on {handed['application_id']} "
            f"({len(items)} note); {str(run.get('answer') or '')[:140]!r}"
        )
    finally:
        core.delete(f"/platform/v1/copilot/automations/{automation['id']}")

    step("9 · The same tools for any MCP client, at one URL")
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    listed = expect(core.post("/mcp", json=rpc), 200, what="MCP tools/list")["result"]["tools"]
    critical = [t["name"] for t in listed if t["annotations"].get("destructiveHint")]
    ok(f"{len(listed)} tools at {CORE}/mcp; marked destructive: {', '.join(critical[:4])}…")

    step("10 · Done: one agent across Kadr, Pazira, Fori and Moaref, on demand and on events")


if __name__ == "__main__":
    sys.exit(main())
