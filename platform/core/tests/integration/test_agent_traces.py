"""An agent run is one OpenTelemetry trace, read back from a real Tempo.

A ``resana-core agents`` process exports its spans over OTLP to Tempo, configured with the file the
observability profile uses. The run waits for an approval in the middle, and a person decides it
through the API, so its turns happen apart in time. All of them, and the tool calls inside them,
end up under one root span named after the agent, whose ids follow from the run.
"""

import asyncio
import base64
import os
import signal
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from harness import MIRROR, ROOT, Core
from test_agent_runtime import AGENT, _agents_process, _decide, _person, _start, _until
from testcontainers.core.container import DockerContainer

from resana_core.ai import tracing
from resana_core.models import AgentRun

pytestmark = pytest.mark.integration

TEMPO_IMAGE = f"{MIRROR}/grafana/tempo:2.10.0"  # the observability profile's image and config


@pytest.fixture(scope="module")
def tempo() -> Iterator[dict[str, str]]:
    container = (
        DockerContainer(TEMPO_IMAGE)
        .with_command(["-config.file=/etc/tempo.yaml"])
        .with_volume_mapping(
            str(ROOT / "deploy" / "observability" / "tempo.yaml"), "/etc/tempo.yaml"
        )
        .with_tmpfs_mount("/var/tempo")
        .with_kwargs(user="0")  # the tmpfs is root's; the compose profile chowns a volume instead
        .with_exposed_ports(3200, 4318)
    )
    with container:
        host = container.get_container_host_ip()
        api = f"http://{host}:{container.get_exposed_port(3200)}"
        deadline = time.monotonic() + 90
        while True:
            try:
                if httpx.get(f"{api}/ready", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline, "Tempo did not become ready"
            time.sleep(0.5)
        yield {"api": api, "otlp": f"http://{host}:{container.get_exposed_port(4318)}"}


def _hex(value: str) -> str:
    """Tempo's JSON carries ids in protobuf's base64; hex is what OpenTelemetry prints."""
    if not value:
        return ""
    return base64.b64decode(value).hex()


def _value(attribute: dict[str, Any]) -> Any:
    raw = attribute.get("value") or {}
    for kind in ("stringValue", "intValue", "boolValue", "doubleValue"):
        if kind in raw:
            return raw[kind]
    return None


def _span(span: dict[str, Any], resource: dict[str, Any]) -> dict[str, Any]:
    return {
        "trace": _hex(span["traceId"]),
        "id": _hex(span["spanId"]),
        "parent": _hex(span.get("parentSpanId", "")),
        "name": span["name"],
        "start": int(span["startTimeUnixNano"]),
        "end": int(span["endTimeUnixNano"]),
        "attributes": {a["key"]: _value(a) for a in span.get("attributes", [])},
        "service": resource.get("service.name"),
    }


def _spans(body: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for batch in body.get("batches") or body.get("resourceSpans") or []:
        resource = {
            a["key"]: _value(a) for a in (batch.get("resource") or {}).get("attributes", [])
        }
        for scope in batch.get("scopeSpans") or batch.get("instrumentationLibrarySpans") or []:
            out.extend(_span(span, resource) for span in scope.get("spans", []))
    return out


async def _trace(api: str, trace_id: str, root_name: str) -> list[dict[str, Any]]:
    """The trace once its root span is in: the root is exported last, when the run ends."""
    deadline = asyncio.get_running_loop().time() + 60
    async with httpx.AsyncClient(timeout=5) as http:
        while True:
            response = await http.get(f"{api}/api/traces/{trace_id}")
            if response.status_code == 200:
                spans = _spans(response.json())
                if any(s["name"] == root_name for s in spans):
                    return spans
            assert asyncio.get_running_loop().time() < deadline, response.text[:500]
            await asyncio.sleep(0.5)


async def test_an_agent_run_is_one_trace_across_its_approval(
    core: Core, testprod: str, core_env: dict[str, str], tmp_path: Path, tempo: dict[str, str]
) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CORE_", "OTEL_"))}
    env.pop("OPENROUTER_API_KEY", None)  # this run never calls a model
    env.update(core_env)
    env.update(
        {
            "CORE_OTEL_ENDPOINT": tempo["otlp"],
            "CORE_AGENTS_POLL_SECONDS": "0.3",
            "OTEL_BSP_SCHEDULE_DELAY": "200",  # the batch span processor's export interval, ms
        }
    )
    process, _ = await _agents_process(env, tmp_path / "agents.log")
    try:
        person = await _person(core, "Traced Owner")
        inputs = {"job_id": "job_support", "candidate": "Leila Moradi", "salary": 720}
        run = await _start(core, person, playbook="send_offer", inputs=inputs)
        waiting = await _until(core, person, run["id"], {"awaiting_approval"}, seconds=30)
        decided_at = time.time_ns()
        await _decide(core, person, waiting["pending_approvals"][0], decision="approve")
        done = await _until(core, person, run["id"], {"succeeded", "failed"}, seconds=30)
        assert done["status"] == "succeeded"
        async with core.rt.sessionmaker() as session:
            row = await session.get(AgentRun, run["id"])
        assert row is not None
        assert row.trace_id
        assert len(row.trace_id) == 32
        assert done["trace_id"] == row.trace_id  # what an operator looks the run up by

        root_name = f"invoke_agent {AGENT}"
        spans = await _trace(tempo["api"], row.trace_id, root_name)
    finally:
        if process.returncode is None:
            process.send_signal(signal.SIGTERM)
            await asyncio.wait_for(process.wait(), 30)

    assert {s["trace"] for s in spans} == {row.trace_id}
    [root] = [s for s in spans if s["name"] == root_name]
    trace_id, root_id = tracing.run_ids(row.id, row.trace_id)
    assert (root["id"], root["parent"]) == (format(root_id, "016x"), "")
    assert format(trace_id, "032x") == row.trace_id
    assert root["attributes"]["gen_ai.operation.name"] == "invoke_agent"
    assert root["attributes"]["gen_ai.conversation.id"] == row.id
    assert root["attributes"]["resana.run_status"] == "succeeded"
    assert root["service"]

    # each turn of the worker hangs off the root; there is one before the decision and one after
    turns = [s for s in spans if s["name"] == f"agent_turn {AGENT}"]
    assert turns
    assert {t["parent"] for t in turns} == {root["id"]}
    assert any(t["end"] < decided_at for t in turns)
    assert any(t["start"] > decided_at for t in turns)
    assert root["start"] <= min(t["start"] for t in turns)
    assert root["end"] >= max(t["end"] for t in turns)

    # the tool calls sit inside the turns that made them, with the class and outcome they had
    turn_ids = {t["id"] for t in turns}
    tools = [s for s in spans if s["name"].startswith("execute_tool ")]
    assert {t["parent"] for t in tools} <= turn_ids
    calls = sorted(
        (s["start"], s["attributes"]["gen_ai.tool.name"], s["attributes"]["resana.outcome"])
        for s in tools
    )
    assert [(name, outcome) for _, name, outcome in calls] == [
        ("testprod.list_jobs", "ok"),
        ("testprod.send_offer", "pending_approval"),
        ("testprod.send_offer", "ok"),
        ("testprod.list_offers", "ok"),
    ]
    assert {s["attributes"]["resana.tool_class"] for s in tools if "send_offer" in s["name"]} == {
        "outward"
    }
    assert "Leila" not in str(spans)  # no trace content unless CORE_AI_TRACE_CONTENT is on
