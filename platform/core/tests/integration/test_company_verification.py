"""Company verification over the Platform API: an owner asks, Resana staff decide, and only a
verified company publishes on Resana's job board, whose events carry the public job URL."""

import secrets
from typing import Any

from harness import Core, Person, new_org, service, sign_up
from sqlalchemy import select

from resana_core.models import OutboxEvent
from resana_core.services.orgs import valid_national_id

V1 = "/platform/v1"


def _national_id() -> str:
    while True:
        head = f"{secrets.randbelow(10**10):010d}"
        for check in "0123456789":
            if valid_national_id(head + check):
                return head + check


async def _published(core: Core, job_id: str) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(OutboxEvent).where(OutboxEvent.key == job_id))).all()
    return [r.payload["data"] for r in rows if r.payload["type"] == "core.job.published"]


async def test_staff_verify_a_company_that_then_publishes_jobs(core: Core, staff: Person) -> None:
    owner = await sign_up(core, "Verify Owner")
    org = await new_org(core, owner, "Verify Owner Co")
    member = await sign_up(core, "Not A Member")
    fori = await service(core, "fori-api", org)
    job = {
        "external_id": f"job-{secrets.token_hex(4)}",
        "title": "Barista",
        "description_fa": "Make coffee for our guests in a busy café in Tehran, full time.",
        "city": "Tehran",
    }

    refused = await core.http.post(f"{V1}/jobs", json=job, headers={**fori, "X-Resana-Org": org})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"].endswith("company_not_verified")

    bad = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Verify Owner PJS", "national_id": "12345678901"},
        headers=owner.auth(org),
    )
    assert bad.status_code == 422, bad.text
    outsider = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Verify Owner PJS", "national_id": _national_id()},
        headers=member.auth(),
    )
    assert outsider.status_code == 404, outsider.text

    asked = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Verify Owner PJS", "national_id": _national_id()},
        headers=owner.auth(org),
    )
    assert asked.status_code == 201, asked.text
    assert asked.json()["company_verified"] is False
    assert asked.json()["request"]["status"] == "pending"
    again = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Verify Owner PJS", "national_id": _national_id()},
        headers=owner.auth(org),
    )
    assert again.status_code == 409, again.text

    not_staff = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=owner.auth(org)
    )
    assert not_staff.status_code == 403, not_staff.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification",
        json={"approve": True, "note": "Checked against the official gazette."},
        headers=staff.auth(),
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["company_verified"] is True
    assert decided.json()["request"]["status"] == "approved"
    seen = await core.http.get(f"{V1}/orgs/{org}/verification", headers=staff.auth())
    assert seen.json()["verified_at"] == decided.json()["verified_at"]
    nothing_pending = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=staff.auth()
    )
    assert nothing_pending.status_code == 404

    published = await core.http.post(f"{V1}/jobs", json=job, headers={**fori, "X-Resana-Org": org})
    assert published.status_code == 201, published.text
    body = published.json()
    assert body["url"] == f"{core.rt.settings.public_url.rstrip('/')}/jobs/{body['id']}"
    events = await _published(core, body["id"])
    assert [e["url"] for e in events] == [body["url"]]
    assert events[0]["external_id"] == job["external_id"]
