"""What a product sees of a marketplace job, on a Core with real Redpanda.

``core.job.published`` and ``core.job.updated`` carry the job's title, city, the org's display name
and the job's page, so another product (Moaref's referral suggestions) can show the job without
reading it back. ``GET /platform/v1/jobs/{job_id}`` gives the publishing product its own job
whatever its status, and any product the board's public fields of a job open on the board.
"""

import secrets
from typing import Any

from harness import Core, Person, kafka_event, new_org, service, sign_up
from test_company_verification import _national_id

from resana_core import outbox

V1 = "/platform/v1"


async def _verified_org(core: Core, staff: Person, owner: Person, name: str) -> str:
    org = await new_org(core, owner, name)
    asked = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": f"{name} PJS", "national_id": _national_id()},
        headers=owner.auth(org),
    )
    assert asked.status_code == 201, asked.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=staff.auth()
    )
    assert decided.status_code == 200, decided.text
    return org


async def _relayed(core: Core, redpanda: str, kind: str, match: dict[str, Any]) -> dict[str, Any]:
    while await outbox.relay_once(core.rt.sessionmaker, core.rt.publisher):
        pass
    event = await kafka_event(redpanda, "core.job", kind, match)
    return dict(event["data"])


async def test_job_events_and_the_job_api_show_the_job(
    s3_core: Core, s3_staff: Person, redpanda: str
) -> None:
    core = s3_core
    owner = await sign_up(core, "Display Owner")
    name = f"Display Café {secrets.token_hex(2)}"
    org = await _verified_org(core, s3_staff, owner, name)
    fori = await service(core, "fori-api", org)
    other = await service(core, "testprod-api")
    body = {
        "external_id": f"display-{secrets.token_hex(4)}",
        "title": "Barista",
        "description_fa": "Make coffee for our guests in a busy café in Tehran, full time.",
        "city": "Tehran",
        "salary": {"min": 300, "max": 400, "visible": False},
        "questions": [{"id": "q1", "text": "Weekends?"}],
    }
    published = await core.http.post(f"{V1}/jobs", json=body, headers=fori)
    assert published.status_code == 201, published.text
    job_id = published.json()["id"]
    url = published.json()["url"]

    data = await _relayed(core, redpanda, "core.job.published", {"job_id": job_id})
    assert data == {
        "job_id": job_id,
        "external_id": body["external_id"],
        "product": "fori",
        "title": "Barista",
        "city": "Tehran",
        "org_name": name,
        "url": url,
    }

    # the publishing product reads its own job in full; another product reads the board's fields
    own = await core.http.get(f"{V1}/jobs/{job_id}", headers=fori)
    assert own.status_code == 200, own.text
    assert own.json()["external_id"] == body["external_id"]
    assert (own.json()["salary_min"], own.json()["salary_visible"]) == (300, False)
    assert own.json()["questions"] == body["questions"]
    public = await core.http.get(f"{V1}/jobs/{job_id}", headers=other)
    assert public.status_code == 200, public.text
    shown = public.json()
    assert (shown["title"], shown["city"], shown["org_name"], shown["url"]) == (
        "Barista",
        "Tehran",
        name,
        url,
    )
    assert shown["status"] == "published"
    assert shown["salary_min"] is None  # not shown on the board
    assert not {"external_id", "questions", "salary_visible", "apply_url"} & set(shown)
    # a person's token is not a product's
    person = await core.http.get(f"{V1}/jobs/{job_id}", headers=owner.auth())
    assert person.status_code == 403, person.text
    assert (await core.http.get(f"{V1}/jobs/mjob_missing", headers=other)).status_code == 404

    # paused: core.job.updated carries the display fields; the job leaves the board
    paused = await core.http.patch(f"{V1}/jobs/{job_id}", json={"status": "paused"}, headers=fori)
    assert paused.status_code == 200, paused.text
    data = await _relayed(core, redpanda, "core.job.updated", {"job_id": job_id})
    assert (data["status"], data["title"], data["city"], data["org_name"], data["url"]) == (
        "paused",
        "Barista",
        "Tehran",
        name,
        url,
    )
    assert (await core.http.get(f"{V1}/jobs/{job_id}", headers=other)).status_code == 404
    mine = await core.http.get(f"{V1}/jobs/{job_id}", headers=fori)
    assert mine.json()["status"] == "paused"

    # edited and published again: core.job.published with the new title
    again = await core.http.patch(
        f"{V1}/jobs/{job_id}",
        json={"status": "published", "title": "Head barista", "city": "Shiraz"},
        headers=fori,
    )
    assert again.status_code == 200, again.text
    data = await _relayed(
        core, redpanda, "core.job.published", {"job_id": job_id, "title": "Head barista"}
    )
    assert (data["city"], data["org_name"]) == ("Shiraz", name)
    assert (await core.http.get(f"{V1}/jobs/{job_id}", headers=other)).json()["city"] == "Shiraz"

    # an edit alone is an update
    edited = await core.http.patch(f"{V1}/jobs/{job_id}", json={"city": "Tabriz"}, headers=fori)
    assert edited.status_code == 200, edited.text
    data = await _relayed(core, redpanda, "core.job.updated", {"job_id": job_id, "city": "Tabriz"})
    assert (data["status"], data["title"]) == ("published", "Head barista")

    # closed: off the board for everyone else, still the publisher's to read
    closed = await core.http.patch(f"{V1}/jobs/{job_id}", json={"status": "closed"}, headers=fori)
    assert closed.status_code == 200, closed.text
    assert (await core.http.get(f"{V1}/jobs/{job_id}", headers=other)).status_code == 404
    mine = await core.http.get(f"{V1}/jobs/{job_id}", headers=fori)
    assert mine.json()["status"] == "closed"
    assert mine.json()["closed_at"]
    await owner.browser.aclose()
