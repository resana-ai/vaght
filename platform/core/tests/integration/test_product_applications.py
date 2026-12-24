"""A product hands a consented referral to an organization's job (POST /applications), and only
an open job takes one: once the job is paused or closed, Core answers 409 ``job_not_open``."""

import secrets
from typing import Any

from harness import Core, Person, new_org, service, sign_up
from test_company_verification import _national_id

V1 = "/platform/v1"


async def _refer(
    core: Core, moaref: dict[str, str], org: str, job_id: str, candidate: Person
) -> Any:
    grant = await core.http.post(
        f"{V1}/grants",
        json={"subject": candidate.user_id, "audience": org, "purpose": "moaref.referral"},
        headers={**moaref, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert grant.status_code == 201, grant.text
    return await core.http.post(
        f"{V1}/applications",
        json={
            "org_id": org,
            "job_id": job_id,
            "candidate_user_id": f"user:{candidate.user_id}",
            "grant_id": grant.json()["id"],
            "note": "Worked with her for three years.",
        },
        headers={**moaref, "Idempotency-Key": secrets.token_hex(8)},
    )


async def test_applications_reach_only_open_jobs(core: Core, staff: Person) -> None:
    owner = await sign_up(core, "Referral Owner")
    org = await new_org(core, owner, f"Referral Works {secrets.token_hex(2)}")
    asked = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Referral Works PJS", "national_id": _national_id()},
        headers=owner.auth(org),
    )
    assert asked.status_code == 201, asked.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=staff.auth()
    )
    assert decided.status_code == 200, decided.text
    kadr = await service(core, "kadr", org)
    moaref = await service(core, "moaref-api", org)
    external = f"ref-{secrets.token_hex(4)}"
    published = await core.http.post(
        f"{V1}/jobs",
        json={
            "external_id": external,
            "title": "Backend engineer",
            "description_fa": "Build and run the services our customers rely on, full time.",
            "city": "Tehran",
        },
        headers=kadr,
    )
    assert published.status_code == 201, published.text
    job_id = published.json()["id"]

    first = await _refer(core, moaref, org, job_id, await sign_up(core, "Open Referral"))
    assert first.status_code == 201, first.text
    assert first.json()["status"] == "submitted"

    for status in ("paused", "closed"):
        changed = await core.http.patch(
            f"{V1}/jobs/{job_id}", json={"status": status}, headers=kadr
        )
        assert changed.status_code == 200, changed.text
        # by Core's job id and by the product's own id alike
        for named in (job_id, external):
            late = await _refer(core, moaref, org, named, await sign_up(core, "Late Referral"))
            assert late.status_code == 409, late.text
            problem = late.json()
            assert problem["type"].endswith("job_not_open")
            assert problem["job_status"] == status
