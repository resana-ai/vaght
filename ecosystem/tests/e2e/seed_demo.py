"""A realistic demo company on a running Resana Hire Stack: one sign-in, every product populated.

    python tests/e2e/seed_demo.py        (after bin/resana-hire up, on a fresh stack)

DigiNow (Negar's company) gets its data through the same tools Resana Copilot uses (Core's /mcp)
and the products' own APIs, so what you see in every product is consistent:

- Kadr: a published senior backend developer job, with three people Ahanroba handed over;
- Pazira: two new hires starting in the coming weeks;
- Fori: a fulfilment centre with a published part-time opening;
- Moaref: an active referral program with Kadr's job open for referrals.

The company's copilot is trusted for outward actions while the script runs and asks again
afterwards. Things that already exist are left alone, so running it twice is harmless.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from agent_journey import (
    FORI,
    FORI_SCOPES,
    MOAREF,
    MOAREF_SCOPES,
    NEGAR,
    call_tool,
    fori_branch,
    moaref_program,
    product_client,
)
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

JOB_TITLE = "Senior backend developer"
JOB_BRIEF = (
    "We are hiring a senior backend developer in Tehran (on-site) to design and run our Python "
    "and FastAPI services on PostgreSQL, with Docker and Kubernetes. Five or more years of "
    "experience, clear writing and care for code reviews."
)
CANDIDATES = [
    ("Sara Mohammadi", "sara.mohammadi@example.com", "+989121110001", "Backend engineer, 6 years"),
    ("Omid Rahimi", "omid.rahimi@example.com", "+989121110002", "Python developer, 5 years"),
    ("Leila Hosseini", "leila.hosseini@example.com", "+989121110003", "Platform engineer, 7 years"),
]
NEW_HIRES = [
    ("Arman Karimi", "09121110011", JOB_TITLE, 16),
    ("Nazanin Farahani", "09121110012", "Product designer", 9),
]


def kadr_job(core: httpx.Client) -> dict[str, Any]:
    jobs = call_tool(core, "kadr.list_jobs", {"status": "all", "q": JOB_TITLE})["items"]
    job = next((j for j in jobs if j["title"] == JOB_TITLE), None)
    if job is None:
        created = call_tool(
            core,
            "kadr.create_job",
            {
                "title": JOB_TITLE,
                "raw_text": JOB_BRIEF,
                "city": "Tehran",
                "remote_type": "onsite",
                "employment_type": "full_time",
            },
        )
        job = {"job_id": created["job_id"], "status": created.get("status", "draft")}
    if job["status"] != "open":
        call_tool(
            core,
            "kadr.publish_job",
            {"job_id": job["job_id"], "channels": [{"channel": "careers"}]},
        )
    return job


def candidates(org: str, job_id: str) -> int:
    partner = service_token("ahanroba-api", "kadr.transfers:write")
    handed = 0
    for name, email, phone, headline in CANDIDATES:
        res = httpx.post(
            f"{KADR}/v1/transfers",
            headers={"Authorization": f"Bearer {partner}", "X-Resana-Org": org},
            json={
                "job_id": job_id,
                "candidate": {"name": name, "email": email, "phone": phone, "headline": headline},
                "source": {"product": "ahanroba", "ref": f"tal_{email.split('@')[0]}"},
                "consent_basis": "candidate_opt_in",
            },
            timeout=60,
        )
        if res.status_code == 201:
            handed += 1
        elif res.status_code != 409:
            fail(f"transfer of {name}: HTTP {res.status_code} {res.text[:300]}")
    return handed


def new_hires(core: httpx.Client) -> list[str]:
    known = {
        i["display_name"]
        for i in call_tool(core, "pazira.get_onboarding_status", {"starting_within_days": 60})[
            "items"
        ]
    }
    started = []
    for name, mobile, position, days in NEW_HIRES:
        if name in known:
            continue
        call_tool(
            core,
            "pazira.start_onboarding",
            {
                "name": name,
                "mobile": mobile,
                "position_title": position,
                "start_date": (datetime.now(UTC).date() + timedelta(days=days)).isoformat(),
            },
        )
        started.append(name)
    return started


def fori_opening(core: httpx.Client, branch: dict[str, Any]) -> str:
    openings = call_tool(core, "fori.list_branch_openings", {"branch_ids": [branch["id"]]})
    if openings["items"]:
        return "already open"
    draft = call_tool(
        core,
        "fori.create_opening",
        {
            "title": "Warehouse packer",
            "employment_type": "part_time",
            "pay": {"min": 1_200_000_000, "period": "monthly", "insurance": True},
            "allocations": [{"branch_id": branch["id"], "headcount": 3}],
            "shifts": [
                {"name": "Morning", "weekdays": [0, 1, 2, 3, 4], "start": "08:00", "end": "14:00"},
                {"name": "Evening", "weekdays": [0, 1, 2, 3, 4], "start": "14:00", "end": "20:00"},
            ],
        },
    )
    requisition = draft.get("requisition_id") or draft.get("id")
    call_tool(core, "fori.publish_opening", {"requisition_id": requisition})
    return str(requisition)


def referrals(moaref: httpx.Client) -> str:
    program = moaref_program(moaref)
    open_jobs = moaref.get("/v1/jobs", params={"q": JOB_TITLE}).json().get("items", [])
    if not any(j["status"] == "open" for j in open_jobs):
        suggestion = wait_for(
            "Kadr's job as a referral suggestion in Moaref",
            lambda: next(
                (
                    j
                    for j in moaref.get("/v1/jobs/suggestions", params={"source": "kadr"}).json()
                    if j["title"] == JOB_TITLE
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
        for job in moaref.get("/v1/jobs", params={"q": JOB_TITLE}).json()["items"]:
            if job["status"] == "draft":
                current = moaref.get(f"/v1/jobs/{job['id']}")
                expect(
                    moaref.patch(
                        f"/v1/jobs/{job['id']}",
                        json={"status": "open"},
                        headers={"If-Match": current.headers["ETag"]},
                    ),
                    200,
                    what="open the referable job",
                )
    for membership in expect(moaref.get("/v1/me"), 200, what="Moaref me").get("programs", []):
        if not membership["accepted"]:
            moaref.post(
                "/v1/me/terms/accept",
                json={"program_id": membership["id"], "version": membership["terms_version"]},
            )
    return str(program["name"])


def main() -> None:
    step("1 · Negar signs in once")
    token = sign_in("kadr-web", "http://kadr.localhost:3100/api/auth/callback", KADR_SCOPES, NEGAR)
    org = claims(token)["orgs"][0]
    core = httpx.Client(
        base_url=CORE,
        headers={"Authorization": f"Bearer {token}", "X-Resana-Org": org},
        timeout=180,
    )
    expect(
        core.put("/platform/v1/copilot/settings", json={"autonomy": "trusted"}), 200, what="trust"
    )
    try:
        step("2 · Kadr: a published job, and three people from Ahanroba's talent pool")
        job = kadr_job(core)
        ok(f"{JOB_TITLE} ({job['job_id']}) is open; {candidates(org, job['job_id'])} handed over")

        step("3 · Pazira: new hires starting in the coming weeks")
        ok(f"onboarding started for {new_hires(core) or 'nobody new'}")

        step("4 · Fori: a fulfilment centre with a part-time opening")
        fori = product_client(
            FORI,
            sign_in("fori-web", "http://fori.localhost:3400/api/auth/callback", FORI_SCOPES, NEGAR),
            org,
        )
        branch = fori_branch(fori)
        ok(f"{branch['name']}: {fori_opening(core, branch)}")

        step("5 · Moaref: Kadr's job open for referrals")
        moaref = product_client(
            MOAREF,
            sign_in(
                "moaref-web", "http://moaref.localhost:3300/api/auth/callback", MOAREF_SCOPES, NEGAR
            ),
            org,
        )
        ok(f"program {referrals(moaref)} is active with {JOB_TITLE} open for referrals")
    finally:
        core.put("/platform/v1/copilot/settings", json={"autonomy": "ask"})
    step("6 · Ready: sign in at http://core.localhost:8080/copilot as negar@diginow.example")


if __name__ == "__main__":
    sys.exit(main())
