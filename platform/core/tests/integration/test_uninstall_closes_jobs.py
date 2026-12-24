"""Uninstalling a product closes its jobs in that organization, on a Core of its own with real
Redpanda.

A verified company has Fori and Kadr installed. Fori publishes one job and pauses another; Kadr
publishes a third. An owner uninstalls Fori: in the same transaction Fori's two jobs close and
``core.job.closed`` (reason ``product_uninstalled``) for each lands on the ``core.job`` Kafka
topic. Fori's jobs leave the board, the job search API and their pages, and a referral to one
answers 409 ``job_not_open``. Kadr's job is untouched. A job an older release left published
stays off the board and refuses applications all the same, and the
``uninstalled-product-jobs`` backfill closes it, once. Installing Fori again reopens nothing;
Fori publishes the job again and it is back.
"""

import secrets
from typing import Any

from harness import Core, Person, kafka_event, new_org, service, sign_up
from sqlalchemy import select, update
from test_company_verification import _national_id
from test_product_applications import _refer

from resana_core import outbox
from resana_core.models import AuditEvent, MarketJob, OutboxEvent
from resana_core.services import marketplace

V1 = "/platform/v1"


async def _closed_reasons(core: Core, job_id: str) -> list[str]:
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(OutboxEvent).where(OutboxEvent.key == job_id))).all()
    return [r.payload["data"]["reason"] for r in rows if r.payload["type"] == "core.job.closed"]


async def _statuses(core: Core, ids: list[str]) -> list[str]:
    async with core.rt.sessionmaker() as session:
        rows = {
            r.id: r.status
            for r in (await session.scalars(select(MarketJob).where(MarketJob.id.in_(ids)))).all()
        }
    return [rows[i] for i in ids]


async def _listed(core: Core, owner: Person, word: str) -> set[str]:
    """The job ids the board page and the search API both show for ``word``."""
    found = await core.http.get(f"{V1}/search/jobs", params={"q": word}, headers=owner.auth())
    assert found.status_code == 200, found.text
    api = {i["id"] for i in found.json()["items"]}
    board = (await core.http.get("/jobs", params={"q": word})).text
    assert {i for i in api if f"/jobs/{i}" in board} == api
    return api


async def test_uninstalling_a_product_closes_its_jobs_in_the_org(
    s3_core: Core, s3_staff: Person, redpanda: str
) -> None:
    core = s3_core
    owner = await sign_up(core, "Uninstalling Owner")
    org = await new_org(core, owner, f"Uninstall Works {secrets.token_hex(2)}")
    asked = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Uninstall Works PJS", "national_id": _national_id()},
        headers=owner.auth(org),
    )
    assert asked.status_code == 201, asked.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=s3_staff.auth()
    )
    assert decided.status_code == 200, decided.text
    fori = await service(core, "fori-api", org)
    kadr = await service(core, "kadr", org)
    moaref = await service(core, "moaref-api", org)

    word = f"uninstall{secrets.token_hex(4)}"
    posted: list[dict[str, Any]] = []
    for n, headers in ((1, fori), (2, fori), (3, kadr)):
        body = {
            "external_id": f"uninstall-{n}-{secrets.token_hex(4)}",
            "title": f"{word} cashier {n}",
            "description_fa": "Serve customers at our busy shop in Shiraz, full time, from Saturday.",
            "city": "Shiraz",
        }
        res = await core.http.post(f"{V1}/jobs", json=body, headers=headers)
        assert res.status_code == 201, res.text
        posted.append({**body, "id": res.json()["id"]})
    ids = [j["id"] for j in posted]
    open_fori, paused_fori, kadr_job = ids
    paused = await core.http.patch(
        f"{V1}/jobs/{paused_fori}", json={"status": "paused"}, headers=fori
    )
    assert paused.status_code == 200, paused.text

    assert await _listed(core, owner, word) == {open_fori, kadr_job}
    assert (await core.http.get(f"/jobs/{open_fori}")).status_code == 200
    before = await _refer(core, moaref, org, open_fori, await sign_up(core, "Early Referral"))
    assert before.status_code == 201, before.text

    removed = await core.http.delete(f"{V1}/orgs/{org}/products/fori", headers=owner.auth(org))
    assert removed.status_code == 204, removed.text

    # in the uninstall's transaction: Fori's published and paused jobs closed, Kadr's untouched
    assert await _statuses(core, ids) == ["closed", "closed", "published"]
    assert await _closed_reasons(core, open_fori) == ["product_uninstalled"]
    assert await _closed_reasons(core, paused_fori) == ["product_uninstalled"]
    assert await _closed_reasons(core, kadr_job) == []
    async with core.rt.sessionmaker() as session:
        audit_meta = await session.scalar(
            select(AuditEvent.meta).where(
                AuditEvent.org_id == org, AuditEvent.action == "product.uninstalled"
            )
        )
    assert audit_meta == {"jobs_closed": 2}

    # off the board, the search API and the job pages; referrals refused
    assert await _listed(core, owner, word) == {kadr_job}
    assert (await core.http.get(f"/jobs/{open_fori}")).status_code == 404
    assert (await core.http.get(f"/jobs/{kadr_job}")).status_code == 200
    late = await _refer(core, moaref, org, open_fori, await sign_up(core, "Late Referral"))
    assert late.status_code == 409, late.text
    assert late.json()["type"].endswith("job_not_open")
    assert late.json()["job_status"] == "closed"

    # on the Kafka topics products consume
    while await outbox.relay_once(core.rt.sessionmaker, core.rt.publisher):
        pass
    for job_id in (open_fori, paused_fori):
        event = await kafka_event(redpanda, "core.job", "core.job.closed", {"job_id": job_id})
        assert event["data"]["reason"] == "product_uninstalled"
        assert event["data"]["product"] == "fori"
        assert (event["tenantid"], event["subject"]) == (org, job_id)
    uninstalled = await kafka_event(
        redpanda, "core.product", "core.product.uninstalled", {"org_id": org, "product": "fori"}
    )
    assert uninstalled["tenantid"] == org

    # a job an older release left published after uninstalling: still off the board, still no
    # applications, and the backfill closes it once
    async with core.rt.sessionmaker() as session, session.begin():
        await session.execute(
            update(MarketJob).where(MarketJob.id == paused_fori).values(status="published")
        )
    assert await _listed(core, owner, word) == {kadr_job}
    assert (await core.http.get(f"/jobs/{paused_fori}")).status_code == 404
    left = await _refer(core, moaref, org, paused_fori, await sign_up(core, "Stale Referral"))
    assert left.status_code == 409, left.text
    assert left.json()["type"].endswith("job_not_open")
    assert left.json()["job_status"] == "published"
    assert await marketplace.backfill_uninstalled_product_jobs(core.rt.sessionmaker) >= 1
    assert await _statuses(core, [paused_fori]) == ["closed"]
    assert await _closed_reasons(core, paused_fori) == ["product_uninstalled"] * 2
    await marketplace.backfill_uninstalled_product_jobs(core.rt.sessionmaker)
    assert len(await _closed_reasons(core, paused_fori)) == 2  # nothing left to close

    # installing Fori again reopens nothing; Fori publishes the job again
    installed = await core.http.put(f"{V1}/orgs/{org}/products/fori", headers=owner.auth(org))
    assert installed.status_code in (200, 201), installed.text
    assert await _statuses(core, ids) == ["closed", "closed", "published"]
    assert await _listed(core, owner, word) == {kadr_job}
    fori = await service(core, "fori-api", org)
    republished = await core.http.post(f"{V1}/jobs", json=posted[0], headers=fori)
    assert republished.status_code in (200, 201), republished.text
    assert republished.json()["id"] == open_fori
    assert await _statuses(core, [open_fori]) == ["published"]
    assert await _listed(core, owner, word) == {open_fori, kadr_job}
    assert (await core.http.get(f"/jobs/{open_fori}")).status_code == 200
    again = await _refer(core, moaref, org, open_fori, await sign_up(core, "New Referral"))
    assert again.status_code == 201, again.text
    await owner.browser.aclose()
