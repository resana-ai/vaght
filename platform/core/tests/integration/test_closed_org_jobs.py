"""Closing an organization closes its jobs, on a Core of its own with real Redpanda.

A verified company publishes two jobs through a product; both are on the board, in the job
search API and on the company page. The owner closes the organization: in the same transaction
both jobs close and ``core.job.closed`` (reason ``org_closed``) for each lands on the
``core.job`` Kafka topic. The jobs are gone from the board and the search API, their pages and
the company page answer 404. The product may still close a job (a no-op that emits nothing), but
publishing or editing one answers 409 ``org_closed``. A job an older release left published in a
closed organization stays off the board all the same, and ``resana-core backfill closed-org-jobs``
closes such jobs, once.
"""

import asyncio
import os
import secrets
import sys
from datetime import UTC, datetime
from typing import Any

from harness import Core, Person, kafka_event, new_org, service, sign_up
from sqlalchemy import select, update
from test_company_verification import _national_id

from resana_core import outbox
from resana_core.models import AuditEvent, MarketJob, Org, OutboxEvent

V1 = "/platform/v1"


async def _closed_events(core: Core, job_id: str) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(OutboxEvent).where(OutboxEvent.key == job_id))).all()
    return [r.payload["data"] for r in rows if r.payload["type"] == "core.job.closed"]


async def test_closing_an_org_closes_its_jobs_everywhere(
    s3_core: Core, s3_staff: Person, redpanda: str
) -> None:
    core = s3_core
    owner = await sign_up(core, "Closing Owner")
    org = await new_org(core, owner, f"Closing Works {secrets.token_hex(2)}")
    asked = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Closing Works PJS", "national_id": _national_id()},
        headers=owner.auth(org),
    )
    assert asked.status_code == 201, asked.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=s3_staff.auth()
    )
    assert decided.status_code == 200, decided.text
    slug = (await core.http.get(f"{V1}/orgs/{org}", headers=owner.auth(org))).json()["slug"]
    fori = await service(core, "fori-api", org)

    word = f"closing{secrets.token_hex(4)}"
    jobs: list[dict[str, Any]] = []
    for n in (1, 2):
        body = {
            "external_id": f"close-{n}-{secrets.token_hex(4)}",
            "title": f"{word} barista {n}",
            "description_fa": "Make coffee for our guests in a busy café in Tehran, full time.",
            "city": "Tehran",
        }
        res = await core.http.post(f"{V1}/jobs", json=body, headers=fori)
        assert res.status_code == 201, res.text
        jobs.append({**body, "id": res.json()["id"]})
    ids = [j["id"] for j in jobs]

    board = await core.http.get("/jobs", params={"q": word})
    assert all(f"/jobs/{i}" in board.text for i in ids)
    found = await core.http.get(f"{V1}/search/jobs", params={"q": word}, headers=owner.auth())
    assert sorted(i["id"] for i in found.json()["items"]) == sorted(ids)
    assert (await core.http.get(f"/jobs/{ids[0]}")).status_code == 200
    company = await core.http.get(f"/companies/{slug}")
    assert company.status_code == 200
    assert f"/jobs/{ids[0]}" in company.text

    closed = await core.http.post(f"{V1}/orgs/{org}/close", headers=owner.auth(org))
    assert closed.status_code == 200, closed.text

    # in the same transaction: both jobs closed, one event each, the count in the audit trail
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(MarketJob).where(MarketJob.id.in_(ids)))).all()
        audit_meta = await session.scalar(
            select(AuditEvent.meta).where(
                AuditEvent.org_id == org, AuditEvent.action == "org.closed"
            )
        )
    assert {r.status for r in rows} == {"closed"}
    assert all(r.closed_at is not None for r in rows)
    assert audit_meta == {"jobs_closed": 2}
    for job in jobs:
        events = await _closed_events(core, job["id"])
        assert events == [
            {
                "job_id": job["id"],
                "external_id": job["external_id"],
                "product": "fori",
                "reason": "org_closed",
            }
        ], events

    # gone from the board, the search API, the job pages and the company page
    board = await core.http.get("/jobs", params={"q": word})
    assert board.status_code == 200
    assert not any(f"/jobs/{i}" in board.text for i in ids)
    found = await core.http.get(f"{V1}/search/jobs", params={"q": word}, headers=owner.auth())
    assert found.json() == {"items": [], "total": 0, "page": 1, "per_page": 20}
    for job_id in ids:
        assert (await core.http.get(f"/jobs/{job_id}")).status_code == 404
    assert (await core.http.get(f"/companies/{slug}")).status_code == 404

    # on the Kafka topic products consume
    while await outbox.relay_once(core.rt.sessionmaker, core.rt.publisher):
        pass
    for job_id in ids:
        event = await kafka_event(redpanda, "core.job", "core.job.closed", {"job_id": job_id})
        assert event["data"]["reason"] == "org_closed"
        assert (event["tenantid"], event["subject"]) == (org, job_id)

    # the product may still close or withdraw a job, but not publish or edit one
    patched = await core.http.patch(f"{V1}/jobs/{ids[0]}", json={"status": "closed"}, headers=fori)
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "closed"
    assert len(await _closed_events(core, ids[0])) == 1  # already closed: nothing new to tell
    for change in ({"status": "published"}, {"status": "paused"}, {"title": f"{word} manager"}):
        refused = await core.http.patch(f"{V1}/jobs/{ids[1]}", json=change, headers=fori)
        assert refused.status_code == 409, (change, refused.text)
        assert refused.json()["type"].endswith("org_closed"), refused.json()
    again = await core.http.post(f"{V1}/jobs", json=jobs[1], headers=fori)
    assert again.status_code == 409, again.text
    assert again.json()["type"].endswith("org_closed")
    missing = await core.http.patch(
        f"{V1}/jobs/mjob_missing", json={"status": "closed"}, headers=fori
    )
    assert missing.status_code == 404

    # a job an older release left published in a closed org is still kept off the board
    async with core.rt.sessionmaker() as session, session.begin():
        await session.execute(
            update(MarketJob).where(MarketJob.id == ids[0]).values(status="published")
        )
    board = await core.http.get("/jobs", params={"q": word})
    assert f"/jobs/{ids[0]}" not in board.text
    found = await core.http.get(f"{V1}/search/jobs", params={"q": word}, headers=owner.auth())
    assert found.json()["total"] == 0
    assert (await core.http.get(f"/jobs/{ids[0]}")).status_code == 404
    withdrawn = await core.http.patch(
        f"{V1}/jobs/{ids[0]}", json={"status": "closed"}, headers=fori
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert [e["reason"] for e in await _closed_events(core, ids[0])] == ["org_closed", "product"]
    await owner.browser.aclose()


async def _backfill(core_env: dict[str, str]) -> str:
    """``resana-core backfill closed-org-jobs``, as an operator runs it, against the test Core."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CORE_")}
    env.update(core_env)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "resana_core",
        "backfill",
        "closed-org-jobs",
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await process.communicate()
    text = out.decode()
    assert process.returncode == 0, text
    return text


async def test_backfill_closes_jobs_that_closed_orgs_left_open(
    core: Core, staff: Person, core_env: dict[str, str]
) -> None:
    owner = await sign_up(core, "Legacy Owner")
    org = await new_org(core, owner, f"Legacy Works {secrets.token_hex(2)}")
    live_owner = await sign_up(core, "Live Owner")
    live_org = await new_org(core, live_owner, f"Live Works {secrets.token_hex(2)}")
    for who, where in ((owner, org), (live_owner, live_org)):
        asked = await core.http.post(
            f"{V1}/orgs/{where}/verification",
            json={"legal_name": "Works PJS", "national_id": _national_id()},
            headers=who.auth(where),
        )
        assert asked.status_code == 201, asked.text
        decided = await core.http.post(
            f"{V1}/admin/orgs/{where}/verification", json={"approve": True}, headers=staff.auth()
        )
        assert decided.status_code == 200, decided.text
    ids: list[str] = []
    for where in (org, org, live_org):
        res = await core.http.post(
            f"{V1}/jobs",
            json={
                "external_id": f"legacy-{secrets.token_hex(4)}",
                "title": "Warehouse lead",
                "description_fa": "Run the night shift of our warehouse in Karaj, full time.",
                "city": "Karaj",
            },
            headers=await service(core, "kadr", where),
        )
        assert res.status_code == 201, res.text
        ids.append(res.json()["id"])
    paused = await core.http.patch(
        f"{V1}/jobs/{ids[1]}", json={"status": "paused"}, headers=await service(core, "kadr", org)
    )
    assert paused.status_code == 200, paused.text

    # an org an older release closed: the org is gone, its jobs were left as they were
    async with core.rt.sessionmaker() as session, session.begin():
        await session.execute(update(Org).where(Org.id == org).values(deleted_at=datetime.now(UTC)))

    out = await _backfill(core_env)
    closed = int(out.split("closed ")[1].split(" ")[0])
    assert closed >= 2, out
    async with core.rt.sessionmaker() as session:
        rows = {
            r.id: r
            for r in (await session.scalars(select(MarketJob).where(MarketJob.id.in_(ids)))).all()
        }
        audit_meta = await session.scalar(
            select(AuditEvent.meta).where(
                AuditEvent.org_id == org, AuditEvent.action == "jobs.closed"
            )
        )
    assert [rows[i].status for i in ids] == ["closed", "closed", "published"]
    assert rows[ids[0]].closed_at is not None
    assert audit_meta == {"jobs_closed": 2, "reason": "org_closed"}
    for job_id in ids[:2]:
        assert [e["reason"] for e in await _closed_events(core, job_id)] == ["org_closed"]
    assert await _closed_events(core, ids[2]) == []

    # idempotent: nothing left to close, nothing more emitted
    again = await _backfill(core_env)
    assert "closed 0 job(s)" in again, again
    for job_id in ids[:2]:
        assert len(await _closed_events(core, job_id)) == 1
