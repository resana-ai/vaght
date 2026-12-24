"""Core's agent runtime driving real runs: playbooks whose steps go through the MCP gateway to the
test product's real MCP server, approvals that pause and resume a run, the SSE stream, cancelling,
budgets checked against the run's real usage rows, and crash recovery with real ``resana-core
agents`` processes, one of which is killed with SIGKILL in the middle of an outward call.

Tests marked ``llm`` let a real free model drive the loop and are skipped without an OpenRouter
key (``OPENROUTER_API_KEY``).
"""

import asyncio
import contextlib
import json
import os
import secrets
import signal
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from harness import Core, Person, free_port, new_org, sign_up
from prometheus_client import REGISTRY
from sqlalchemy import func, select

from resana_core.agents.runtime import AgentWorker
from resana_core.mcp.gateway import Principal
from resana_core.models import (
    AgentRun,
    AgentStep,
    AgentToolCall,
    AiCall,
    Approval,
    LedgerEntry,
    OutboxEvent,
)

pytestmark = pytest.mark.integration

V1 = "/platform/v1"
AGENT = "testprod.offer_bot"
needs_key = pytest.mark.skipif(
    not os.environ.get("OPENROUTER_API_KEY"), reason="no OpenRouter key in the environment"
)


@pytest.fixture
async def worker(core: Core, testprod: str) -> AsyncIterator[AgentWorker]:
    """An agent worker inside the test process, for the tests that do not kill one."""
    agent = AgentWorker(core.rt, worker_id=f"test-{secrets.token_hex(3)}", concurrency=2)
    stop = asyncio.Event()
    task = asyncio.create_task(agent.run(stop))
    yield agent
    stop.set()
    await asyncio.wait_for(task, 60)


async def _person(core: Core, name: str) -> Person:
    person = await sign_up(core, name)
    await new_org(core, person, f"{name} {secrets.token_hex(3)}")
    return person


async def _start(
    core: Core,
    person: Person,
    *,
    playbook: str | None = None,
    inputs: dict[str, Any] | None = None,
    message: str | None = None,
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"agent": AGENT}
    if playbook:
        body["playbook"] = playbook
    if inputs:
        body["inputs"] = inputs
    if message:
        body["message"] = message
    if budget:
        body["budget"] = budget
    response = await core.http.post(f"{V1}/agents/runs", json=body, headers=person.auth())
    assert response.status_code == 201, response.text
    return dict(response.json())


async def _run(core: Core, person: Person, run_id: str) -> dict[str, Any]:
    response = await core.http.get(f"{V1}/agents/runs/{run_id}", headers=person.auth())
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _until(
    core: Core, person: Person, run_id: str, statuses: set[str], seconds: float = 60
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + seconds
    while True:
        run = await _run(core, person, run_id)
        if run["status"] in statuses:
            return run
        assert asyncio.get_running_loop().time() < deadline, run
        await asyncio.sleep(0.2)


async def _stream(
    core: Core, person: Person, run_id: str, after: int | None = None
) -> tuple[list[dict[str, Any]], str]:
    """Read the run's server-sent events until ``end``: its steps and the status it ended in."""
    headers = person.auth()
    if after is not None:
        headers["Last-Event-ID"] = str(after)
    steps: list[dict[str, Any]] = []
    event = ""
    async with (
        asyncio.timeout(120),
        core.http.stream("GET", f"{V1}/agents/runs/{run_id}/stream", headers=headers) as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event == "step":
                steps.append(json.loads(line[6:]))
            elif line.startswith("data: ") and event == "end":
                return steps, str(json.loads(line[6:])["status"])
    raise AssertionError("the stream ended without an end event")


async def _decide(core: Core, person: Person, approval_id: str, **body: Any) -> dict[str, Any]:
    response = await core.http.post(
        f"{V1}/approvals/{approval_id}/decision", json=body, headers=person.auth()
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _offers(core: Core, person: Person) -> list[dict[str, Any]]:
    """The offers the test product holds for the person's organisation, asked through the gateway
    the way any MCP client asks."""
    assert person.org_id
    principal = Principal(
        user_id=person.user_id, org_id=person.org_id, agent=AGENT, client_id="kadr-web"
    )
    outcome = await core.rt.ai.tools.call(principal, "testprod.list_offers", {})
    assert outcome.status == "ok", outcome
    return list(outcome.result["offers"])


async def _tool_calls(core: Core, run_id: str) -> list[AgentToolCall]:
    async with core.rt.sessionmaker() as session:
        rows = await session.scalars(
            select(AgentToolCall)
            .where(AgentToolCall.run_id == run_id)
            .order_by(AgentToolCall.created_at)
        )
        return list(rows.all())


async def _events(core: Core, event_type: str, key: str) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.key == key).order_by(OutboxEvent.id)
            )
        ).all()
    return [dict(r.payload["data"]) for r in rows if r.payload.get("type") == event_type]


COUNTED = (
    ("core_agent_tool_calls_total", "read", "ok"),
    ("core_agent_tool_calls_total", "outward", "pending_approval"),
    ("core_agent_tool_calls_total", "outward", "ok"),
    ("core_mcp_tool_calls_total", "testprod", "ok"),
    ("core_mcp_tool_calls_total", "testprod", "pending_approval"),
)


def _sample(name: str, first: str, second: str) -> float:
    labels = (
        {"tool_class": first, "decision": second}
        if name == "core_agent_tool_calls_total"
        else {"product": first, "outcome": second}
    )
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_a_playbook_reads_waits_for_approval_streams_and_finishes(
    core: Core, worker: AgentWorker
) -> None:
    person = await _person(core, "Playbook Owner")
    inputs = {"job_id": "job_backend", "candidate": "Sara Rahimi", "salary": 900}
    counted = {key: _sample(*key) for key in COUNTED}
    run = await _start(core, person, playbook="send_offer", inputs=inputs)
    assert (run["status"], run["agent"], run["executor"]) == ("queued", AGENT, "core")

    steps, end = await _stream(core, person, run["id"])
    assert end == "awaiting_approval"
    assert [s["kind"] for s in steps] == ["assistant", "tool_result", "tool_result", "status"]
    plan = steps[0]["payload"]
    assert plan["source"] == "plan"
    seq = steps[0]["seq"]
    assert [c["id"] for c in plan["tool_calls"]] == [f"{seq}:0", f"{seq}:1", f"{seq}:2"]
    # {salary} alone keeps the input's type, so the product gets an integer
    assert plan["tool_calls"][1]["arguments"] == inputs
    jobs, offer = steps[1]["payload"], steps[2]["payload"]
    assert (jobs["tool"], jobs["status"]) == ("testprod.list_jobs", "ok")
    token = jobs["outcome"]["result"]["token"]
    assert token["aud"] == ["testprod"]
    assert token["act"]["run"] == run["id"]
    assert token["act"]["agent"] == AGENT
    assert (offer["tool"], offer["status"]) == ("testprod.send_offer", "pending_approval")
    approval_id = offer["approval_id"]

    waiting = await _run(core, person, run["id"])
    assert waiting["status"] == "awaiting_approval"
    assert waiting["pending_approvals"] == [approval_id]
    seen = (await core.http.get(f"{V1}/approvals/{approval_id}", headers=person.auth())).json()
    assert (seen["action"], seen["run_id"], seen["tool_class"]) == (
        "testprod.send_offer",
        run["id"],
        "outward",
    )
    assert seen["payload"] == inputs
    assert await _offers(core, person) == []  # nothing went out before the decision

    await _decide(core, person, approval_id, decision="approve", edits={"salary": 950})
    more, end = await _stream(core, person, run["id"], after=steps[-1]["seq"])
    assert end == "succeeded"
    results = [s["payload"] for s in more if s["kind"] == "tool_result"]
    assert [(r["tool"], r["status"]) for r in results] == [
        ("testprod.send_offer", "ok"),
        ("testprod.list_offers", "ok"),
    ]
    assert results[0]["outcome"]["result"]["offer"]["salary"] == 950  # the approved edit

    done = await _run(core, person, run["id"])
    assert [r["status"] for r in done["output"]["results"]] == ["ok", "ok", "ok"]
    assert done["usage"]["tool_calls"] == 3
    assert done["usage"]["model_calls"] == 0
    offers = await _offers(core, person)
    assert [(o["candidate"], o["salary"]) for o in offers] == [("Sara Rahimi", 950)]

    calls = await _tool_calls(core, run["id"])
    assert [c.idempotency_key for c in calls] == [f"{run['id']}:{seq}:{n}" for n in range(3)]
    assert [c.status for c in calls] == ["executed"] * 3
    assert calls[1].approval_id == approval_id
    async with core.rt.sessionmaker() as session:
        ledger = (
            await session.scalars(select(LedgerEntry).where(LedgerEntry.run_id == run["id"]))
        ).all()
        approval = await session.get(Approval, approval_id)
    assert [(e.action, e.tool_class, e.approval_id) for e in ledger] == [
        ("testprod.send_offer", "outward", approval_id)
    ]
    assert approval is not None
    assert approval.outcome == "executed"
    completed = await _events(core, "core.agent.run_completed", run["id"])
    assert [(e["status"], e["agent"]) for e in completed] == [("succeeded", AGENT)]
    assert "Sara" not in json.dumps(completed)  # events carry ids, not personal data
    # what the metrics endpoint shows: the run's four calls, one of them held for a person, and
    # the gateway's calls of both (the test's own two list_offers are not the agent's)
    assert {key: _sample(*key) - counted[key] for key in COUNTED} == {
        ("core_agent_tool_calls_total", "read", "ok"): 2,
        ("core_agent_tool_calls_total", "outward", "pending_approval"): 1,
        ("core_agent_tool_calls_total", "outward", "ok"): 1,
        ("core_mcp_tool_calls_total", "testprod", "ok"): 5,
        ("core_mcp_tool_calls_total", "testprod", "pending_approval"): 1,
    }
    assert REGISTRY.get_sample_value("core_mcp_product_up", {"product": "testprod"}) == 1


async def test_a_rejected_step_ends_the_playbook_without_acting(
    core: Core, worker: AgentWorker
) -> None:
    person = await _person(core, "Rejecting Owner")
    inputs = {"job_id": "job_support", "candidate": "Reza Karimi", "salary": 700}
    run = await _start(core, person, playbook="send_offer", inputs=inputs)
    waiting = await _until(core, person, run["id"], {"awaiting_approval"})
    await _decide(
        core, person, waiting["pending_approvals"][0], decision="reject", note="Not this week"
    )
    done = await _until(core, person, run["id"], {"cancelled", "failed", "succeeded"})
    assert done["status"] == "cancelled"
    assert done["status_reason"] == "testprod.send_offer: rejected"
    statuses = [r["status"] for r in done["output"]["results"]]
    assert statuses == ["ok", "rejected", "skipped"]
    assert "Not this week" in done["output"]["results"][1]["message"]
    assert await _offers(core, person) == []
    assert [c.tool for c in await _tool_calls(core, run["id"])] == [
        "testprod.list_jobs",
        "testprod.send_offer",
    ]


async def test_cancelling_a_waiting_run_withdraws_its_approval(
    core: Core, worker: AgentWorker
) -> None:
    person = await _person(core, "Cancelling Owner")
    inputs = {"job_id": "job_support", "candidate": "Mina Ahmadi", "salary": 650}
    run = await _start(core, person, playbook="send_offer", inputs=inputs)
    waiting = await _until(core, person, run["id"], {"awaiting_approval"})
    cancelled = await core.http.post(f"{V1}/agents/runs/{run['id']}/cancel", headers=person.auth())
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    approval = (
        await core.http.get(
            f"{V1}/approvals/{waiting['pending_approvals'][0]}", headers=person.auth()
        )
    ).json()
    assert approval["status"] == "cancelled"
    assert await _offers(core, person) == []
    # the product hears that nobody will decide it, and the held tool call is closed with it
    decided = await _events(core, "core.approval.decided", approval["id"])
    assert [(e["decision"], e["run_id"]) for e in decided] == [("cancelled", run["id"])]
    held = [c for c in await _tool_calls(core, run["id"]) if c.tool == "testprod.send_offer"]
    assert [c.status for c in held] == ["decided_cancelled"]
    late = await core.http.post(
        f"{V1}/approvals/{approval['id']}/decision",
        json={"decision": "approve"},
        headers=person.auth(),
    )
    assert late.status_code == 409, late.text


async def test_a_run_never_makes_more_tool_calls_than_its_budget(
    core: Core, worker: AgentWorker
) -> None:
    person = await _person(core, "Budget Owner")
    run = await _start(core, person, playbook="look_around", budget={"max_tool_calls": 2})
    done = await _until(core, person, run["id"], {"budget_exhausted", "succeeded", "failed"})
    assert done["status"] == "budget_exhausted"
    assert done["status_reason"] == "tool call budget of 2 used up"
    async with core.rt.sessionmaker() as session:
        rows = await session.scalar(
            select(func.count(AgentToolCall.id)).where(AgentToolCall.run_id == run["id"])
        )
    assert rows == 2  # the rows the gateway wrote, not a counter the loop keeps
    assert done["usage"]["tool_calls"] == 2


def _pid(worker_id: str | None) -> int:
    assert worker_id
    return int(worker_id.split(":")[1])


async def _agents_process(env: dict[str, str], log: Path) -> tuple[asyncio.subprocess.Process, int]:
    port = free_port()
    with log.open("wb") as out:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "resana_core",
            "agents",
            "--port",
            str(port),
            "--concurrency",
            "2",
            env=env,
            stdout=out,
            stderr=out,
        )
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
        for _ in range(300):
            with contextlib.suppress(httpx.HTTPError):
                if (await http.get("/readyz")).status_code == 200:
                    return process, port
            if process.returncode is not None:
                break
            await asyncio.sleep(0.1)
    output = await asyncio.to_thread(log.read_text)
    raise AssertionError(f"the agents process did not start: {output}")


async def test_a_killed_worker_s_run_is_resumed_elsewhere_and_the_offer_goes_out_once(
    core: Core, testprod: str, core_env: dict[str, str], tmp_path: Path
) -> None:
    lease = 3
    env = {k: v for k, v in os.environ.items() if not k.startswith("CORE_")}
    env.pop("OPENROUTER_API_KEY", None)  # these processes never call a model
    env.update(core_env)
    env.update(
        {
            "CORE_AGENTS_LEASE_SECONDS": str(lease),
            "CORE_AGENTS_POLL_SECONDS": "0.3",
            "CORE_AGENTS_SHUTDOWN_SECONDS": "2",
            "CORE_LOG_LEVEL": "INFO",
        }
    )
    processes = [
        await _agents_process(env, tmp_path / "agents-a.log"),
        await _agents_process(env, tmp_path / "agents-b.log"),
    ]
    try:
        person = await _person(core, "Crash Owner")
        inputs = {
            "job_id": "job_backend",
            "candidate": "Nika Sadeghi",
            "salary": 1200,
            "hold_seconds": 8,
        }
        run = await _start(core, person, playbook="send_offer_slowly", inputs=inputs)
        waiting = await _until(core, person, run["id"], {"awaiting_approval"}, seconds=30)
        await _decide(core, person, waiting["pending_approvals"][0], decision="approve")

        # the offer is out at the product, which holds its answer back: kill whoever sent it
        deadline = asyncio.get_running_loop().time() + 20
        while not any(o["candidate"] == "Nika Sadeghi" for o in await _offers(core, person)):
            assert asyncio.get_running_loop().time() < deadline, "the offer never went out"
            await asyncio.sleep(0.2)
        async with core.rt.sessionmaker() as session:
            held = await session.get(AgentRun, run["id"])
            assert held is not None
            owner, lease_until = held.lease_owner, held.lease_until
            sending = await session.scalar(
                select(AgentToolCall).where(
                    AgentToolCall.run_id == run["id"], AgentToolCall.tool == "testprod.send_offer"
                )
            )
        assert sending is not None
        assert sending.status == "running"
        assert lease_until is not None
        victim = _pid(owner)
        survivor = next(p for p, _ in processes if p.pid != victim)
        assert {p.pid for p, _ in processes} == {victim, survivor.pid}
        os.kill(victim, signal.SIGKILL)
        killed_at = datetime.now(UTC)

        done = await _until(
            core, person, run["id"], {"failed", "succeeded", "cancelled"}, seconds=40
        )
        async with core.rt.sessionmaker() as session:
            recovered = (
                await session.scalars(
                    select(AgentStep).where(
                        AgentStep.run_id == run["id"], AgentStep.kind == "recovered"
                    )
                )
            ).all()
            final = await session.get(AgentRun, run["id"])
        # the other worker took the run over once the dead one's lease had run out
        assert len(recovered) == 1
        assert recovered[0].payload["previous_worker"] == owner
        assert _pid(recovered[0].payload["worker"]) == survivor.pid
        assert lease_until > killed_at  # the dead worker's lease was still good when it died
        assert recovered[0].created_at >= lease_until
        assert final is not None
        assert final.attempts == 1

        # the offer went out exactly once: the interrupted call was reported, not repeated
        calls = [c for c in await _tool_calls(core, run["id"]) if c.tool == "testprod.send_offer"]
        assert len(calls) == 1
        assert calls[0].status == "interrupted"
        assert "interrupted and may have run" in (calls[0].error or "")
        offers = [o for o in await _offers(core, person) if o["candidate"] == "Nika Sadeghi"]
        assert len(offers) == 1
        assert done["status"] == "failed"
        assert done["status_reason"] == "testprod.send_offer: error"
        assert [r["status"] for r in done["output"]["results"]] == ["error", "skipped"]

        # a clean stop: SIGTERM, the process lets go of its runs and exits by itself
        survivor.send_signal(signal.SIGTERM)
        assert await asyncio.wait_for(survivor.wait(), 30) == 0
    finally:
        for process, _ in processes:
            if process.returncode is None:
                process.kill()
                await process.wait()


@pytest.mark.llm
@needs_key
async def test_a_model_drives_the_loop_through_the_product_s_tools(
    core: Core, worker: AgentWorker
) -> None:
    person = await _person(core, "Model Driver")
    run = await _start(
        core,
        person,
        message="Which open jobs does the test product have in Shiraz? Look them up with the "
        "testprod tools, then answer with the job title.",
    )
    done = await _until(core, person, run["id"], {"succeeded", "failed", "budget_exhausted"}, 240)
    assert done["status"] == "succeeded", done
    assert "support" in str(done["output"]["answer"]).lower()
    steps = done["step_list"]
    called = [
        c["name"]
        for s in steps
        if s["kind"] == "assistant"
        for c in s["payload"].get("tool_calls") or []
    ]
    assert "testprod.list_jobs" in called
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(AiCall).where(AiCall.run_id == run["id"]))).all()
    ok = [r for r in rows if r.status == "ok"]
    assert done["usage"]["model_calls"] == len(ok) >= 2
    assert done["usage"]["tokens"] == sum(r.input_tokens + r.output_tokens for r in ok)
    assert {r.product for r in ok} == {"testprod"}


@pytest.mark.llm
@needs_key
async def test_a_run_never_uses_more_tokens_than_its_budget(
    core: Core, worker: AgentWorker
) -> None:
    person = await _person(core, "Token Budget")
    limit = 1600
    run = await _start(
        core,
        person,
        message="List the open jobs of the test product with the testprod tools, then name them.",
        budget={"max_tokens": limit},
    )
    done = await _until(core, person, run["id"], {"succeeded", "failed", "budget_exhausted"}, 240)
    assert done["status"] in ("succeeded", "budget_exhausted"), done
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(AiCall).where(AiCall.run_id == run["id"]))).all()
    used = sum(r.input_tokens + r.output_tokens for r in rows if r.status == "ok")
    assert 0 < used <= limit  # the real usage rows, as the provider reported them
    assert done["usage"]["tokens"] == used
    if done["status"] == "budget_exhausted":
        assert "token budget" in done["status_reason"]
