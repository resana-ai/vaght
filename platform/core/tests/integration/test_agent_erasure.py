"""Erasing an account ends what Core's agents were doing for the person, for good.

A recruiter leaves a run waiting for a decision, a queued run, a finished run, a product's
approval still waiting on their behalf and an approved one that left a one-shot grant. They ask to
be deleted and the scheduler's erasure job runs once the grace window has ended: every open run and
approval is cancelled, the grant is gone, and no decision, message, new approval, policy check or
worker brings any of it back. A run whose person merely left the org is stopped by the worker.
"""

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from harness import Core, Person, accept_invitation, service, sign_up
from sqlalchemy import func, select
from test_agent_runtime import (
    AGENT,
    V1,
    _decide,
    _events,
    _offers,
    _person,
    _start,
    _tool_calls,
    _until,
)

from resana_core.agents import policy
from resana_core.agents import service as agents
from resana_core.agents.runtime import GONE, AgentWorker
from resana_core.models import AgentRun, AgentToolCall, Approval, AuditEvent, PolicyGrant, User
from resana_core.services import erasure

pytestmark = pytest.mark.integration

ENDED = {"succeeded", "failed", "cancelled", "budget_exhausted"}


@contextlib.asynccontextmanager
async def _worker(core: Core) -> AsyncIterator[AgentWorker]:
    agent = AgentWorker(core.rt, worker_id=f"test-{secrets.token_hex(3)}", concurrency=2)
    stop = asyncio.Event()
    task = asyncio.create_task(agent.run(stop))
    try:
        yield agent
    finally:
        stop.set()
        await asyncio.wait_for(task, 60)


async def _team(core: Core, name: str) -> tuple[Person, Person]:
    owner = await _person(core, f"{name} Owner")
    assert owner.org_id
    member = await sign_up(core, f"{name} Recruiter")
    invite = await core.http.post(
        f"{V1}/orgs/{owner.org_id}/invitations",
        json={"email": member.email, "role": "recruiter"},
        headers=owner.auth(),
    )
    assert invite.status_code == 201, invite.text
    await accept_invitation(core, member)
    member.org_id = owner.org_id
    return owner, member


async def _ask(core: Core, headers: dict[str, str], person: Person, payload: dict[str, Any]) -> Any:
    """The test product asks for a person to approve an offer made on ``person``'s behalf."""
    return await core.http.post(
        f"{V1}/approvals",
        json={
            "action": "send_offer",
            "agent": AGENT,
            "subject": f"user:{person.user_id}",
            "payload": payload,
            "org_id": person.org_id,
        },
        headers={**headers, "Idempotency-Key": f"offer-{secrets.token_hex(6)}"},
    )


async def _calls(core: Core, run_ids: list[str]) -> dict[str, list[tuple[str, str]]]:
    return {r: [(c.tool, c.status) for c in await _tool_calls(core, r)] for r in run_ids}


async def test_erasing_an_account_ends_every_run_and_approval_left_open_for_it(
    core: Core, testprod: str
) -> None:
    owner, member = await _team(core, "Erasure")
    org = owner.org_id
    assert org
    offer = {"job_id": "job_backend", "candidate": "Nima Farahani", "salary": 800}
    async with _worker(core):
        waiting = await _start(core, member, playbook="send_offer", inputs=offer)
        finished = await _start(core, member, playbook="look_around")
        waiting = await _until(core, member, waiting["id"], {"awaiting_approval"})
        await _until(core, member, finished["id"], {"succeeded"})
    queued = await _start(core, member, playbook="send_offer", inputs={**offer, "salary": 850})
    [run_approval] = waiting["pending_approvals"]
    testprod_api = await service(core, "testprod-api", org)
    asked = await _ask(core, testprod_api, member, offer)
    assert asked.status_code == 201, asked.text
    granted = await _ask(core, testprod_api, member, {**offer, "salary": 900})
    assert granted.status_code == 201, granted.text
    asked_id, granted_id = asked.json()["id"], granted.json()["id"]
    await _decide(core, owner, granted_id, decision="approve")  # leaves a one-shot grant
    runs = [waiting["id"], queued["id"], finished["id"]]
    calls = await _calls(core, runs)
    assert calls[queued["id"]] == []

    dsr = await core.http.post(
        f"{V1}/me/dsr",
        json={"kind": "delete"},
        headers={
            "Authorization": f"Bearer {member.token}",
            "Idempotency-Key": f"erase-{secrets.token_hex(6)}",
        },
    )
    assert dsr.status_code == 202, dsr.text
    assert dsr.json()["status"] == "scheduled"
    later = datetime.now(UTC) + timedelta(hours=core.rt.settings.dsr_erase_after_hours, minutes=5)
    assert await erasure.erase_due(core.rt, now=later) >= 1

    async with core.rt.sessionmaker() as session:
        person = await session.get(User, member.user_id)
        rows = (
            await session.scalars(select(AgentRun).where(AgentRun.on_behalf_of == member.user_id))
        ).all()
        approvals = (
            await session.scalars(select(Approval).where(Approval.on_behalf_of == member.user_id))
        ).all()
        grants = await session.scalar(
            select(func.count())
            .select_from(PolicyGrant)
            .where(PolicyGrant.subject == member.user_id)
        )
        waiting_call = await session.scalar(
            select(AgentToolCall).where(AgentToolCall.approval_id == run_approval)
        )
        erased = (
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.action == "user.erased", AuditEvent.subject == member.user_id
                )
            )
        ).one()
    assert person is not None
    assert person.erased_at is not None
    assert {r.id: (r.status, r.status_reason) for r in rows if r.id != finished["id"]} == {
        waiting["id"]: ("cancelled", agents.ERASED),
        queued["id"]: ("cancelled", agents.ERASED),
    }
    assert {r.id: r.status for r in rows}[finished["id"]] == "succeeded"  # ended runs stay
    assert {a.id: (a.status, a.decided_via) for a in approvals} == {
        run_approval: ("cancelled", "erasure"),
        asked_id: ("cancelled", "erasure"),
        granted_id: ("approved", "api"),
    }
    assert waiting_call is not None
    assert waiting_call.status == "decided_cancelled"
    assert grants == 0
    assert {k: erased.meta[k] for k in ("agent_runs_cancelled", "approvals_cancelled")} == {
        "agent_runs_cancelled": 2,
        "approvals_cancelled": 2,
    }
    assert erased.meta["policy_grants"] == 1
    # the product hears that nobody will decide its request, and why a run ended
    assert [e["decision"] for e in await _events(core, "core.approval.decided", asked_id)] == [
        "cancelled"
    ]
    completed = await _events(core, "core.agent.run_completed", queued["id"])
    assert [(e["status"], e["reason"]) for e in completed] == [("cancelled", agents.ERASED)]

    # nothing brings any of it back: not a late decision, a message, a new request or a check
    for approval_id in (run_approval, asked_id):
        late = await core.http.post(
            f"{V1}/approvals/{approval_id}/decision",
            json={"decision": "approve"},
            headers=owner.auth(),
        )
        assert late.status_code == 409, late.text
    nudge = await core.http.post(
        f"{V1}/agents/runs/{finished['id']}/messages",
        json={"content": "One more look, please"},
        headers=owner.auth(),
    )
    assert nudge.status_code == 409, nudge.text
    assert nudge.json()["detail"] == policy.PERSON_GONE
    again = await _ask(core, testprod_api, member, offer)
    assert again.status_code == 422, again.text
    assert again.json()["detail"] == policy.PERSON_GONE
    check = await core.http.post(
        f"{V1}/policies/check",
        json={
            "agent": AGENT,
            "subject": f"user:{member.user_id}",
            "action": "testprod.list_jobs",
            "org_id": org,
        },
        headers=testprod_api,
    )
    assert check.status_code == 200, check.text
    assert (check.json()["decision"], check.json()["reason"]) == ("deny", policy.PERSON_GONE)
    mine = await core.http.get(f"{V1}/agents/runs/{queued['id']}", headers=member.auth())
    assert mine.status_code == 401

    # a worker that is up and doing the owner's work leaves the erased person's runs alone
    async with _worker(core):
        own = await _start(core, owner, playbook="look_around")
        assert (await _until(core, owner, own["id"], ENDED))["status"] == "succeeded"
    for run_id in runs:
        assert (await _until(core, owner, run_id, ENDED, seconds=5))["status"] in (
            "cancelled",
            "succeeded",
        )
    assert await _calls(core, runs) == {
        **calls,
        waiting["id"]: [
            (tool, "decided_cancelled" if tool == "testprod.send_offer" else status)
            for tool, status in calls[waiting["id"]]
        ],
    }
    assert await _offers(core, owner) == []


async def test_a_run_ends_when_the_person_it_acts_for_leaves_the_organization(
    core: Core, testprod: str
) -> None:
    owner, member = await _team(core, "Leaving")
    org = owner.org_id
    queued = await _start(core, member, playbook="look_around")
    removed = await core.http.delete(
        f"{V1}/orgs/{org}/members/{member.user_id}", headers=owner.auth()
    )
    assert removed.status_code == 204, removed.text
    async with _worker(core):
        done = await _until(core, owner, queued["id"], ENDED)
    assert (done["status"], done["status_reason"], done["error"]) == ("failed", GONE, GONE)
    assert await _tool_calls(core, queued["id"]) == []
