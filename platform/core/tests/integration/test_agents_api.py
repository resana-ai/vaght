"""Approvals, policy checks, runs, the ledger, memory and autonomy, called in the shapes Fori,
Moaref, Pazira, Niroo and Ahanroba send, against the real Core over Postgres, Valkey and Mailpit.
People sign up through the real forms; products use their real client credentials."""

import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from harness import Core, Person, accept_invitation, new_org, service, sign_up
from sqlalchemy import select

from resana_core.agents import approvals
from resana_core.models import OutboxEvent

pytestmark = pytest.mark.integration

V1 = "/platform/v1"


async def _team(core: Core, *roles: str) -> tuple[Person, str, list[Person]]:
    owner = await sign_up(core, "Agents Owner")
    org = await new_org(core, owner, f"Agents {secrets.token_hex(3)}")
    members = []
    for role in roles:
        person = await sign_up(core, f"Team {role}")
        invite = await core.http.post(
            f"{V1}/orgs/{org}/invitations",
            json={"email": person.email, "role": role},
            headers=owner.auth(org),
        )
        assert invite.status_code == 201, invite.text
        await accept_invitation(core, person)
        person.org_id = org
        members.append(person)
    return owner, org, members


async def _events(core: Core, event_type: str, key: str) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.key == key).order_by(OutboxEvent.id)
            )
        ).all()
    return [dict(r.payload["data"]) for r in rows if r.payload.get("type") == event_type]


async def test_policy_check_approval_and_one_shot_grant(core: Core) -> None:
    """Fori only asks Core's policy (its manifest holds core.approvals:read); Moaref asks for the
    approval its outward tool needs, re-checks, reads what was approved and reports the outcome."""
    owner, org, _ = await _team(core)
    fori = await service(core, "fori-api", org)
    publish = {
        "agent": "fori.assistant",
        "subject": owner.user_id,
        "action": "fori.publish_opening",
        "org_id": org,
    }
    first = await core.http.post(f"{V1}/policies/check", json=publish, headers=fori)
    assert first.status_code == 200, first.text
    assert first.json()["decision"] == "approval"
    assert first.json()["tool_class"] == "outward"
    reading = await core.http.post(
        f"{V1}/policies/check",
        json={**publish, "action": "fori.list_slots"},
        headers=fori,
    )
    assert reading.json()["decision"] == "allow"
    # Fori's token may not ask for an approval itself
    refused = await core.http.post(
        f"{V1}/approvals",
        json={**publish, "payload": {"opening_id": "op_1"}},
        headers=fori,
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["scope"] == "core.approvals:write"

    moaref = await service(core, "moaref-api", org)
    check = {
        "agent": "moaref.assistant",
        "subject": owner.user_id,
        "action": "moaref.refer_candidate",
        "org_id": org,
    }
    before = await core.http.post(f"{V1}/policies/check", json=check, headers=moaref)
    assert before.json()["decision"] == "approval"
    asked = await core.http.post(
        f"{V1}/approvals",
        json={
            **check,
            "payload": {"referral_id": "ref_1", "title": "Cashier", "job_id": "job_9"},
        },
        headers=moaref,
    )
    assert asked.status_code == 201, asked.text
    approval_id = asked.json()["id"]
    requested = await _events(core, "core.approval.requested", approval_id)
    assert requested
    assert requested[0]["refs"] == {"referral_id": "ref_1", "job_id": "job_9"}
    assert "title" not in requested[0]

    # the person the agent works for decides on Core
    mine = await core.http.get(
        f"{V1}/approvals", params={"status": "pending"}, headers=owner.auth()
    )
    item = next(a for a in mine.json()["items"] if a["id"] == approval_id)
    assert item["can_decide"] is True
    decided = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "approve", "note": "go ahead"},
        headers=owner.auth(),
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    event = (await _events(core, "core.approval.decided", approval_id))[0]
    assert event["decision"] == "approved"
    assert event["decided_by"] == owner.user_id
    assert event["has_note"] is True
    assert "note" not in event

    # Moaref re-checks before acting: allowed exactly once
    again = await core.http.post(f"{V1}/policies/check", json=check, headers=moaref)
    assert again.json()["decision"] == "allow"
    assert again.json()["approval_id"] == approval_id
    third = await core.http.post(f"{V1}/policies/check", json=check, headers=moaref)
    assert third.json()["decision"] == "approval"

    # Moaref reads what was approved (the event carried no payload) and reports the outcome
    read = await core.http.get(f"{V1}/approvals/{approval_id}", headers=moaref)
    assert read.json()["approved_payload"]["title"] == "Cashier"
    assert read.json()["note"] == "go ahead"
    done = await core.http.put(
        f"{V1}/approvals/{approval_id}/outcome",
        json={"status": "executed", "result": {"referral_id": "ref_1"}},
        headers=moaref,
    )
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "executed"
    ledger = await core.http.get(f"{V1}/agents/ledger", headers=owner.auth())
    assert any(e["approval_id"] == approval_id for e in ledger.json()["items"])

    # one product cannot read or decide another's approvals
    other = await service(core, "testprod-api", org)
    decision = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "reject", "decided_by": owner.user_id},
        headers=other,
    )
    assert decision.status_code == 404
    assert (await core.http.get(f"{V1}/approvals/{approval_id}", headers=other)).status_code == 404


async def test_pazira_critical_idempotency_segregation_and_edits(core: Core) -> None:
    owner, org, (recruiter, viewer) = await _team(core, "recruiter", "viewer")
    pazira = await service(core, "pazira-api", org)

    profile = await core.http.put(
        f"{V1}/agents/autonomy-profiles/pazira.assistant",
        json={"mode": "autonomous_within_limits", "scope": "org"},
        headers=owner.auth(),
    )
    assert profile.status_code == 200, profile.text
    critical = await core.http.post(
        f"{V1}/policies/check",
        json={
            "agent": "pazira.assistant",
            "subject": recruiter.user_id,
            "action": "pazira.complete_probation_review",
            "org_id": org,
        },
        headers=pazira,
    )
    assert critical.json()["decision"] == "approval"
    assert critical.json()["autonomy"] == "autonomous_within_limits"
    outward = await core.http.post(
        f"{V1}/policies/check",
        json={
            "agent": "pazira.assistant",
            "subject": recruiter.user_id,
            "action": "pazira.send_contract_for_signature",
            "org_id": org,
        },
        headers=pazira,
    )
    assert outward.json()["decision"] == "allow"

    body = {
        "agent": "pazira.assistant",
        "subject": recruiter.user_id,
        "action": "pazira.complete_probation_review",
        "payload": {"hire_id": "hire_7", "result": "pass", "start_date": "2026-01-10"},
        "editable": ["start_date"],
        "requested_by": recruiter.user_id,
        "org_id": org,
    }
    key = {"Idempotency-Key": f"probation-{secrets.token_hex(4)}"}
    first = await core.http.post(f"{V1}/approvals", json=body, headers={**pazira, **key})
    assert first.status_code == 201, first.text
    replay = await core.http.post(f"{V1}/approvals", json=body, headers={**pazira, **key})
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    approval_id = first.json()["id"]
    assert first.json()["tool_class"] == "critical"

    # the person who asked may not approve their own request; a viewer may not decide at all
    own = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "approve"},
        headers=recruiter.auth(),
    )
    assert own.status_code == 403, own.text
    looker = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "approve"},
        headers=viewer.auth(),
    )
    assert looker.status_code == 403

    locked = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "approve", "edits": {"result": "fail"}},
        headers=owner.auth(),
    )
    assert locked.status_code == 422, locked.text
    edited = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "approve", "edits": {"start_date": "2026-02-01"}},
        headers=owner.auth(),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["approved_payload"] == {**body["payload"], "start_date": "2026-02-01"}
    late = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision",
        json={"decision": "reject"},
        headers=owner.auth(),
    )
    assert late.status_code == 409


async def test_moaref_observe_profile_denies_and_step_up(core: Core) -> None:
    owner, org, _ = await _team(core)
    moaref = await service(core, "moaref-api", org)
    stepped = await core.http.put(
        f"{V1}/agents/autonomy-profiles/moaref.assistant",
        json={"mode": "observe"},
        headers=owner.auth(),
    )
    assert stepped.status_code == 200, stepped.text
    write = {
        "agent": "moaref.assistant",
        "subject": owner.user_id,
        "action": "moaref.refer_candidate",
        "org_id": org,
    }
    denied = await core.http.post(f"{V1}/policies/check", json=write, headers=moaref)
    assert denied.json()["decision"] == "deny"
    read = await core.http.post(
        f"{V1}/policies/check", json={**write, "action": "moaref.list_referrals"}, headers=moaref
    )
    assert read.json()["decision"] == "allow"

    # changing autonomy needs a recent sign-in, and never a product's token
    product = await core.http.put(
        f"{V1}/agents/autonomy-profiles/moaref.assistant",
        json={"mode": "autonomous_within_limits"},
        headers=moaref,
    )
    assert product.status_code == 403
    settings = core.rt.settings
    window = settings.agents_step_up_seconds
    settings.agents_step_up_seconds = 1
    try:
        await asyncio.sleep(2.1)
        stale = await core.http.put(
            f"{V1}/agents/autonomy-profiles/moaref.assistant",
            json={"mode": "autonomous_within_limits"},
            headers=owner.auth(),
        )
    finally:
        settings.agents_step_up_seconds = window
    assert stale.status_code == 401, stale.text
    assert stale.json()["code"] == "CORE_STEP_UP_REQUIRED"
    profiles = await core.http.get(f"{V1}/agents/autonomy-profiles", headers=owner.auth())
    assert any(
        p["agent"] == "moaref.assistant" and p["mode"] == "observe"
        for p in profiles.json()["items"]
    )


async def test_niroo_runs_memory_and_policy_shapes(core: Core) -> None:
    owner, org, _ = await _team(core)
    niroo = await service(core, "niroo-api")
    key = {"Idempotency-Key": f"run-{secrets.token_hex(4)}"}
    started = await core.http.post(
        f"{V1}/agents/runs",
        json={"agent": "niroo", "subject": f"user:{owner.user_id}", "tenant": org},
        headers={**niroo, **key},
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    assert started.json()["executor"] == "product"
    assert started.json()["status"] == "running"
    replay = await core.http.post(
        f"{V1}/agents/runs",
        json={"agent": "niroo", "subject": f"user:{owner.user_id}", "tenant": org},
        headers={**niroo, **key},
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == run_id

    checked = await core.http.post(
        f"{V1}/policies/check",
        json={
            "agent": "niroo",
            "action": "publish",
            "class": "outward",
            "profile": "autonomous_within_limits",
            "tenant": org,
        },
        headers=niroo,
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["decision"] == "allow"
    assert checked.json()["tool_class"] == "outward"

    approval = await core.http.post(
        f"{V1}/approvals",
        json={
            "agent": "niroo",
            "subject": f"user:{owner.user_id}",
            "action": "invite_batch",
            "class": "outward",
            "summary": "Invite 4 candidates to interview",
            "payload": {"hire_id": "h_1", "candidates": 4},
            "tenant": org,
        },
        headers={**niroo, "Idempotency-Key": f"apv-{secrets.token_hex(4)}"},
    )
    assert approval.status_code == 201, approval.text
    assert approval.json()["action"] == "niroo.invite_batch"
    decided = await core.http.post(
        f"{V1}/approvals/{approval.json()['id']}/decision",
        json={"decision": "approve", "decided_by": owner.user_id, "payload": {"candidates": 3}},
        headers=niroo,
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["decided_by"] == owner.user_id
    assert decided.json()["approved_payload"]["candidates"] == 3

    patched = await core.http.patch(
        f"{V1}/agents/runs/{run_id}",
        json={"status": "succeeded", "output": {"hired": 1}},
        headers={**niroo, "X-Resana-Org": org},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "succeeded"

    stored = await core.http.put(
        f"{V1}/agents/memory",
        json={"agent": "niroo", "tenant": org, "key": "opening_hours", "value": "9 to 17"},
        headers=niroo,
    )
    assert stored.status_code == 201, stored.text
    listed = await core.http.get(
        f"{V1}/agents/memory", params={"agent": "niroo", "tenant": org}, headers=niroo
    )
    assert [m["key"] for m in listed.json()["items"]] == ["opening_hours"]
    foreign = await core.http.put(
        f"{V1}/agents/memory",
        json={"agent": "kadr.assistant", "tenant": org, "key": "x", "value": "y"},
        headers=niroo,
    )
    assert foreign.status_code == 403
    gone = await core.http.delete(f"{V1}/agents/memory/{stored.json()['id']}", headers=niroo)
    assert gone.status_code == 204
    empty = await core.http.get(
        f"{V1}/agents/memory", params={"agent": "niroo", "tenant": org}, headers=niroo
    )
    assert empty.json()["items"] == []


async def test_ahanroba_run_ledger_batch_and_brief_approval(core: Core) -> None:
    owner, org, (recruiter,) = await _team(core, "recruiter")
    ahanroba = await service(core, "ahanroba-api", org)
    mission = f"msn_{secrets.token_hex(4)}"
    started = await core.http.post(
        f"{V1}/agents/runs",
        json={
            "product": "ahanroba",
            "kind": "sourcing_mission",
            "subject_ref": mission,
            "requested_by": recruiter.user_id,
            "title": "Backend engineers",
            "budget": {"max_candidates": 40, "max_cost": 2},
        },
        headers={**ahanroba, "Idempotency-Key": f"run:{mission}"},
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["run_id"]
    assert started.json()["agent"] == "ahanroba.sourcing_mission"
    assert started.json()["on_behalf_of"] == recruiter.user_id

    brief = await core.http.post(
        f"{V1}/approvals",
        json={
            "product": "ahanroba",
            "kind": "mission_brief",
            "action_class": "write",
            "subject_ref": mission,
            "title": "Backend engineers",
            "summary": "Python, PostgreSQL",
            "approver_ids": [recruiter.user_id],
            "requested_by": "ahanroba-agent",
            "payload": {"requirements": [{"text": "Python"}], "queries": ["python backend"]},
        },
        headers={**ahanroba, "Idempotency-Key": f"brief:{mission}"},
    )
    assert brief.status_code == 201, brief.text
    assert brief.json()["approval_id"] == brief.json()["id"]
    assert brief.json()["subject_ref"] == mission
    waiting = await core.http.patch(
        f"{V1}/agents/runs/{run_id}", json={"status": "awaiting_approval"}, headers=ahanroba
    )
    assert waiting.json()["status"] == "awaiting_approval"

    # only the named approver (and owners) may decide
    viewer_list = await core.http.get(f"{V1}/approvals", headers=recruiter.auth())
    assert any(
        a["id"] == brief.json()["id"] and a["can_decide"] for a in viewer_list.json()["items"]
    )
    ok = await core.http.post(
        f"{V1}/approvals/{brief.json()['id']}/decision",
        json={"decision": "approve"},
        headers=recruiter.auth(),
    )
    assert ok.status_code == 200, ok.text

    entries = [
        {
            "run_ref": run_id,
            "product": "ahanroba",
            "subject_ref": mission,
            "step": "plan",
            "action": "ai.mission_planner",
            "detail": {"queries": 3},
            "cost": 0.0,
            "at": datetime.now(UTC).isoformat(),
        },
        {
            "run_ref": run_id,
            "product": "ahanroba",
            "subject_ref": mission,
            "step": "search",
            "action": "search_done",
            "detail": {"found": 12},
            "cost": None,
            "at": None,
        },
    ]
    ledger = await core.http.post(
        f"{V1}/agents/ledger", json={"entries": entries}, headers=ahanroba
    )
    assert ledger.status_code == 201, ledger.text
    assert ledger.json()["count"] == 2
    finished = await core.http.patch(
        f"{V1}/agents/runs/{run_id}",
        json={"status": "budget_exhausted", "reason": "budget"},
        headers=ahanroba,
    )
    assert finished.json()["status"] == "budget_exhausted"
    assert (await _events(core, "core.agent.run_completed", run_id))[0]["status"] == (
        "budget_exhausted"
    )
    seen = await core.http.get(
        f"{V1}/agents/ledger", params={"run_id": run_id}, headers=owner.auth()
    )
    assert {e["action"] for e in seen.json()["items"]} == {
        "ahanroba.ai.mission_planner",
        "ahanroba.search_done",
    }


async def test_people_see_and_delete_their_memory_and_approvals_expire(core: Core) -> None:
    owner, org, (manager,) = await _team(core, "hiring_manager")
    kept = await core.http.post(
        f"{V1}/agents/memory",
        json={"agent": "resana.hire_copilot", "key": "panel", "value": "Sara and Reza"},
        headers=manager.auth(),
    )
    assert kept.status_code == 201, kept.text
    team_wide = await core.http.post(
        f"{V1}/agents/memory",
        json={"agent": "*", "key": "tone", "value": "formal", "scope": "org"},
        headers=manager.auth(),
    )
    assert team_wide.status_code == 403
    mine = await core.http.get(f"{V1}/agents/memory", headers=manager.auth())
    assert [m["key"] for m in mine.json()["items"]] == ["panel"]
    theirs = await core.http.get(f"{V1}/agents/memory", headers=owner.auth(org))
    assert theirs.json()["items"] == []
    removed = await core.http.delete(
        f"{V1}/agents/memory/{kept.json()['id']}", headers=manager.auth()
    )
    assert removed.status_code == 204

    kadr = await service(core, "kadr", org)
    soon = datetime.now(UTC) + timedelta(seconds=1)
    asked = await core.http.post(
        f"{V1}/approvals",
        json={
            "agent": "kadr.assistant",
            "subject": f"user:{manager.user_id}",
            "action": "kadr.send_offer",
            "payload": {"application_id": "app_1"},
            "callback_ref": "offer:app_1",
            "expires_at": soon.isoformat(),
        },
        headers=kadr,
    )
    assert asked.status_code == 201, asked.text
    await asyncio.sleep(1.5)
    async with core.rt.sessionmaker() as session:
        expired = await approvals.expire_due(session, core.rt.settings)
        await session.commit()
    assert expired >= 1
    read = await core.http.get(f"{V1}/approvals/{asked.json()['id']}", headers=kadr)
    assert read.json()["status"] == "expired"
    event = (await _events(core, "core.approval.decided", asked.json()["id"]))[0]
    assert event["decision"] == "expired"
    assert event["callback_ref"] == "offer:app_1"
    assert event["refs"] == {"application_id": "app_1"}
