"""Sandboxes for real. The session's Core runs the docker provider on the test engine's own Docker;
a locally started OpenSandbox server (the ``opensandbox-server`` package, run with ``uvx``) serves
the opensandbox provider through the official SDK. Every command runs in a real sandbox, limits
are hit for real, and the rows, usage records and audit entries checked are the ones Core wrote.
"""

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from harness import MIRROR, Core, Person, free_port, new_org, service, sign_up
from opensandbox import Sandbox as OsbSandbox
from opensandbox import SandboxManager
from opensandbox.config import ConnectionConfig
from opensandbox.models.execd import RunCommandOpts
from opensandbox.models.sandboxes import SandboxFilter
from pydantic import SecretStr
from sqlalchemy import func, select

from resana_core.agents.runtime import AgentWorker
from resana_core.errors import ProblemError
from resana_core.mcp.gateway import Principal
from resana_core.models import (
    AgentToolCall,
    Approval,
    AuditEvent,
    LedgerEntry,
    Sandbox,
    UsageRecord,
)
from resana_core.runtime import Runtime
from resana_core.sandbox.base import LABEL
from resana_core.sandbox.service import FileIn, Owner, Sandboxes, build_provider
from resana_core.workers.scheduler import reap_sandboxes

pytestmark = [pytest.mark.integration, pytest.mark.sandbox]

V1 = "/platform/v1"
MIB = 1024 * 1024
EROFS = 30

PROBE = r"""
import json, os, pathlib, socket, sys
status = dict(
    line.split(":\t", 1)
    for line in pathlib.Path("/proc/self/status").read_text().splitlines()
    if ":\t" in line
)
out = {
    "uid": os.getuid(),
    "cap_eff": status["CapEff"].strip(),
    "no_new_privs": status["NoNewPrivs"].strip(),
    "seccomp": status["Seccomp"].strip(),
    "interfaces": sorted(os.listdir("/sys/class/net")),
}
target = sys.argv[1] if len(sys.argv) > 1 else "1.1.1.1:443"
host, port = target.rsplit(":", 1)
try:
    socket.create_connection((host, int(port)), timeout=3).close()
    out["connect"] = "open"
except OSError as exc:
    out["connect"] = type(exc).__name__
try:
    socket.getaddrinfo("pypi.org", 443)
    out["dns"] = "resolved"
except OSError as exc:
    out["dns"] = type(exc).__name__
for path in ("/etc/probe", "/usr/probe"):
    try:
        pathlib.Path(path).write_text("x")
        out[path] = "written"
    except OSError as exc:
        out[path] = exc.errno
try:
    pathlib.Path("/workspace/ok.txt").write_text("fine")
    out["workspace"] = pathlib.Path("/workspace/ok.txt").read_text()
except OSError as exc:
    out["workspace"] = exc.errno
print(json.dumps(out))
"""

PIDS = r"""
import subprocess
procs = []
try:
    for _ in range(200):
        procs.append(subprocess.Popen(["sleep", "30"]))
except OSError as exc:
    print("refused", exc.errno)
print(len(procs))
for p in procs:
    p.kill()
"""


# ---- helpers ------------------------------------------------------------------------------------


async def _member(core: Core, name: str) -> Person:
    person = await sign_up(core, name)
    await new_org(core, person, f"{name} {secrets.token_hex(3)}")
    return person


async def _create(core: Core, person: Person, **body: Any) -> dict[str, Any]:
    response = await core.http.post(f"{V1}/sandboxes", json=body, headers=person.auth())
    assert response.status_code == 201, response.text
    return dict(response.json())


async def _exec(
    core: Core, headers: dict[str, str], sandbox_id: str, command: str | list[str], **body: Any
) -> dict[str, Any]:
    response = await core.http.post(
        f"{V1}/sandboxes/{sandbox_id}/exec",
        json={"command": command, **body},
        headers=headers,
        timeout=120,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _get(core: Core, headers: dict[str, str], sandbox_id: str) -> dict[str, Any]:
    response = await core.http.get(f"{V1}/sandboxes/{sandbox_id}", headers=headers)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _engine(core: Core) -> httpx.AsyncClient:
    """The Docker engine the sandboxes run on, to look at their containers from outside."""
    socket_path = core.rt.settings.sandbox_docker_host.removeprefix("unix://")
    return httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds=socket_path), base_url="http://docker"
    )


async def _container(core: Core, sandbox_id: str) -> dict[str, Any] | None:
    async with _engine(core) as engine:
        listed = await engine.get(
            "/containers/json",
            params={"all": "true", "filters": json.dumps({"label": [f"{LABEL}={sandbox_id}"]})},
        )
        found = listed.json()
        if not found:
            return None
        inspected = await engine.get(f"/containers/{found[0]['Id']}/json")
        return dict(inspected.json()) if inspected.status_code == 200 else None


async def _gone(core: Core, sandbox_id: str, seconds: float = 30) -> None:
    async with asyncio.timeout(seconds):
        while True:
            if await _container(core, sandbox_id) is None:
                return
            await asyncio.sleep(0.5)


async def _usage(core: Core, org_id: str, product: str) -> int:
    async with core.rt.sessionmaker() as session:
        row = await session.scalar(
            select(UsageRecord.quantity).where(
                UsageRecord.org_id == org_id,
                UsageRecord.product == product,
                UsageRecord.unit == "sandbox_seconds",
            )
        )
    return int(row or 0)


async def _audit(core: Core, sandbox_id: str) -> list[str]:
    async with core.rt.sessionmaker() as session:
        rows = await session.scalars(
            select(AuditEvent.action)
            .where(AuditEvent.subject == sandbox_id)
            .order_by(AuditEvent.id)
        )
        return list(rows.all())


# ---- the docker provider through the API --------------------------------------------------------


async def test_a_docker_sandbox_has_no_network_a_read_only_root_and_no_privileges(
    core: Core,
) -> None:
    person = await _member(core, "Sandbox Owner")
    box = await _create(core, person, limits={"memory_mb": 256, "pids": 64})
    assert box["status"] == "running"
    assert box["provider"] == "docker"
    assert box["limits"]["network"] is False
    put = await core.http.put(
        f"{V1}/sandboxes/{box['id']}/files",
        json={"path": "probe.py", "content": PROBE},
        headers=person.auth(),
    )
    assert put.status_code == 200, put.text

    result = await _exec(core, person.auth(), box["id"], ["python", "probe.py"])
    assert result["exit_code"] == 0, result
    seen = json.loads(result["stdout"])
    assert seen["uid"] == 65534
    assert seen["cap_eff"] == "0000000000000000"
    assert seen["no_new_privs"] == "1"
    assert seen["seccomp"] == "2"  # a seccomp filter is on
    assert seen["interfaces"] == ["lo"]
    assert seen["connect"] != "open"
    assert seen["dns"] != "resolved"
    assert seen["/etc/probe"] == EROFS
    assert seen["/usr/probe"] == EROFS
    assert seen["workspace"] == "fine"

    container = await _container(core, box["id"])
    assert container is not None
    host = container["HostConfig"]
    assert host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges:true" in host["SecurityOpt"]
    assert host["Memory"] == 256 * MIB
    assert host["MemorySwap"] == 256 * MIB
    assert host["NanoCpus"] == int(core.rt.settings.sandbox_cpus * 1_000_000_000)
    assert host["PidsLimit"] == 64
    assert host["AutoRemove"] is True
    assert container["Config"]["User"] == "65534:65534"
    assert container["Config"]["Cmd"] == [str(core.rt.settings.sandbox_ttl_seconds)]

    stopped = await core.http.delete(f"{V1}/sandboxes/{box['id']}", headers=person.auth())
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"
    await _gone(core, box["id"])


async def test_memory_pids_and_wall_clock_limits_hold(core: Core) -> None:
    person = await _member(core, "Sandbox Limits")
    box = await _create(core, person, limits={"memory_mb": 64, "pids": 32})
    auth = person.auth()

    hog = await _exec(
        core, auth, box["id"], ["python", "-c", "b = bytearray(512 * 1024 * 1024); print(len(b))"]
    )
    assert hog["exit_code"] == 137  # the kernel's OOM killer, inside the 64 MiB
    assert hog["timed_out"] is False

    forks = await _exec(core, auth, box["id"], ["python", "-c", PIDS])
    started = int(forks["stdout"].split()[-1])
    assert "refused" in forks["stdout"]
    assert started < 32

    slow = await _exec(core, auth, box["id"], "sleep 30", timeout_seconds=2)
    assert slow["timed_out"] is True
    assert slow["exit_code"] == 137
    assert 1500 <= slow["duration_ms"] < 6000
    assert (await _get(core, auth, box["id"]))["status"] == "running"

    # a command that stops its own kill timer keeps running: Core kills the whole sandbox
    escaped = await _exec(core, auth, box["id"], "kill -STOP $PPID; sleep 60", timeout_seconds=2)
    assert escaped["timed_out"] is True
    assert escaped["exit_code"] is None
    assert 6500 <= escaped["duration_ms"] < 15000
    assert (await _get(core, auth, box["id"]))["status"] == "killed"
    await _gone(core, box["id"])
    after = await core.http.post(
        f"{V1}/sandboxes/{box['id']}/exec", json={"command": "true"}, headers=auth
    )
    assert after.status_code == 410
    assert after.json()["code"] == "CORE_SANDBOX_GONE"


async def test_files_metering_and_audit(core: Core) -> None:
    person = await _member(core, "Sandbox Files")
    auth = person.auth()
    box = await _create(core, person)
    blob = bytes([0, 255, 16, 128])
    put = await core.http.put(
        f"{V1}/sandboxes/{box['id']}/files",
        json={
            "files": [
                {"path": "data/in.csv", "content": "a,b\n1,2\n"},
                {
                    "path": "blob.bin",
                    "content": base64.b64encode(blob).decode(),
                    "encoding": "base64",
                },
            ]
        },
        headers=auth,
    )
    assert put.status_code == 200, put.text
    assert put.json()["files"] == [
        {"path": "/workspace/data/in.csv", "size": 8},
        {"path": "/workspace/blob.bin", "size": 4},
    ]
    listing = await _exec(core, auth, box["id"], "wc -c data/in.csv blob.bin && cat data/in.csv")
    assert "8 data/in.csv" in listing["stdout"]
    assert "4 blob.bin" in listing["stdout"]
    assert listing["stdout"].endswith("a,b\n1,2\n")
    await _exec(
        core, auth, box["id"], ["python", "-c", "open('out.txt','w').write('سلام')"], cwd="data"
    )

    text = await core.http.get(
        f"{V1}/sandboxes/{box['id']}/files", params={"path": "data/out.txt"}, headers=auth
    )
    assert text.json() == {
        "path": "/workspace/data/out.txt",
        "size": len("سلام".encode()),
        "encoding": "utf-8",
        "content": "سلام",
    }
    binary = await core.http.get(
        f"{V1}/sandboxes/{box['id']}/files", params={"path": "blob.bin"}, headers=auth
    )
    assert binary.json()["encoding"] == "base64"
    assert base64.b64decode(binary.json()["content"]) == blob
    missing = await core.http.get(
        f"{V1}/sandboxes/{box['id']}/files", params={"path": "nope.txt"}, headers=auth
    )
    assert missing.status_code == 404
    outside = await core.http.get(
        f"{V1}/sandboxes/{box['id']}/files", params={"path": "../etc/passwd"}, headers=auth
    )
    assert outside.status_code == 422
    escape = await core.http.put(
        f"{V1}/sandboxes/{box['id']}/files",
        json={"path": "../../tmp/x", "content": "x"},
        headers=auth,
    )
    assert escape.status_code == 422

    listed = await core.http.get(f"{V1}/sandboxes", params={"status": "live"}, headers=auth)
    assert [b["id"] for b in listed.json()["items"]] == [box["id"]]
    assert listed.json()["quota"]["unit"] == "sandbox_seconds"
    before = await _usage(core, str(person.org_id), "kadr")
    await asyncio.sleep(1.2)
    stopped = (await core.http.delete(f"{V1}/sandboxes/{box['id']}", headers=auth)).json()
    assert stopped["status"] == "stopped"
    assert stopped["exec_count"] == 2
    assert stopped["seconds_used"] > 0
    metered = await _usage(core, str(person.org_id), "kadr")
    assert metered - before >= 2
    assert await _audit(core, box["id"]) == [
        "sandbox.created",
        "sandbox.exec",
        "sandbox.exec",
        "sandbox.stopped",
    ]
    # stopping twice meters once
    again = await core.http.delete(f"{V1}/sandboxes/{box['id']}", headers=auth)
    assert again.json()["status"] == "stopped"
    assert await _usage(core, str(person.org_id), "kadr") == metered
    late = await core.http.post(
        f"{V1}/sandboxes/{box['id']}/exec", json={"command": "true"}, headers=auth
    )
    assert late.status_code == 410


async def test_a_product_runs_code_once_and_only_its_org_sees_it(core: Core) -> None:
    person = await _member(core, "Sandbox Product")
    stranger = await _member(core, "Sandbox Stranger")
    headers = await service(core, "testprod-api", str(person.org_id))
    code = (
        "import csv, json, pathlib\n"
        "rows = list(csv.DictReader(open('in.csv')))\n"
        "pathlib.Path('out').mkdir()\n"
        "total = sum(int(r['amount']) for r in rows)\n"
        "json.dump({'total': total, 'rows': len(rows)}, open('out/total.json', 'w'))\n"
        "print('done', total)\n"
    )
    response = await core.http.post(
        f"{V1}/sandboxes/run",
        json={
            "code": code,
            "files": [{"path": "in.csv", "content": "name,amount\nx,40\ny,2\n"}],
            "outputs": ["out/total.json", "missing.txt"],
        },
        headers=headers,
        timeout=120,
    )
    assert response.status_code == 200, response.text
    ran = response.json()
    assert ran["exit_code"] == 0
    assert ran["stdout"] == "done 42\n"
    assert json.loads(ran["outputs"][0]["content"]) == {"total": 42, "rows": 2}
    assert ran["outputs"][1]["path"] == "missing.txt"
    assert "error" in ran["outputs"][1]

    row = await _get(core, headers, ran["sandbox_id"])
    assert row["status"] == "stopped"
    assert row["product"] == "testprod"
    await _gone(core, ran["sandbox_id"])
    # the org's owner sees the product's sandbox; another org does not
    assert (await _get(core, person.auth(), ran["sandbox_id"]))["id"] == ran["sandbox_id"]
    hidden = await core.http.get(f"{V1}/sandboxes/{ran['sandbox_id']}", headers=stranger.auth())
    assert hidden.status_code == 404

    failing = await core.http.post(
        f"{V1}/sandboxes/run",
        json={"command": "echo out; echo err >&2; exit 3"},
        headers=headers,
        timeout=120,
    )
    assert failing.json()["exit_code"] == 3
    assert failing.json()["stdout"] == "out\n"
    assert failing.json()["stderr"] == "err\n"


async def test_live_sandbox_cap_and_monthly_quota(core: Core) -> None:
    person = await _member(core, "Sandbox Quota")
    org_id = str(person.org_id)
    tight = core.rt.settings.model_copy(
        update={"sandbox_max_per_org": 1, "sandbox_monthly_seconds": 4}
    )
    boxes = Sandboxes(tight, core.rt.sessionmaker, build_provider(tight))
    owner = Owner(org_id, "testprod", "service:testprod", {"type": "service", "id": "testprod"})
    try:
        first = await boxes.create(owner, ttl_seconds=60)
        with pytest.raises(ProblemError) as crowded:
            await boxes.create(owner)
        assert crowded.value.status == 429
        await asyncio.sleep(4.2)
        with pytest.raises(ProblemError) as spent:
            await boxes.exec(first.id, org_id, ["true"], actor=owner.actor)
        assert spent.value.status == 402
        assert spent.value.extra["unit"] == "sandbox_seconds"
        await boxes.stop(first.id, org_id, actor=owner.actor)
        assert await _usage(core, org_id, "testprod") >= 5
        with pytest.raises(ProblemError) as still_spent:
            await boxes.create(owner)
        assert still_spent.value.status == 402
    finally:
        await boxes.close()


async def test_the_reaper_closes_sandboxes_whose_time_is_over(core: Core) -> None:
    person = await _member(core, "Sandbox Reaper")
    box = await _create(core, person, ttl_seconds=10)
    # the container ends by itself: its only process sleeps for the lifetime, then it is removed
    await asyncio.sleep(10)
    await _gone(core, box["id"])
    assert (await _get(core, person.auth(), box["id"]))["status"] == "running"
    await reap_sandboxes(core.rt)
    reaped = await _get(core, person.auth(), box["id"])
    assert reaped["status"] == "expired"
    assert await _usage(core, str(person.org_id), "kadr") >= 10
    assert (await _audit(core, box["id"]))[-1] == "sandbox.expired"


async def test_an_agent_run_uses_core_run_code(core: Core) -> None:
    person = await _member(core, "Sandbox Agent")
    agent = AgentWorker(core.rt, worker_id=f"test-{secrets.token_hex(3)}", concurrency=1)
    stop = asyncio.Event()
    task = asyncio.create_task(agent.run(stop))
    try:
        started = await core.http.post(
            f"{V1}/agents/runs",
            json={
                "agent": "testprod.offer_bot",
                "playbook": "add_up",
                "inputs": {"numbers": [3, 4, 5]},
            },
            headers=person.auth(),
        )
        assert started.status_code == 201, started.text
        run_id = started.json()["id"]
        async with asyncio.timeout(120):
            while True:
                run = (
                    await core.http.get(f"{V1}/agents/runs/{run_id}", headers=person.auth())
                ).json()
                if run["status"] not in ("queued", "running"):
                    break
                await asyncio.sleep(0.3)
        assert run["status"] == "succeeded", run
    finally:
        stop.set()
        await asyncio.wait_for(task, 60)
    async with core.rt.sessionmaker() as session:
        call = await session.scalar(select(AgentToolCall).where(AgentToolCall.run_id == run_id))
        box = await session.scalar(select(Sandbox).where(Sandbox.run_id == run_id))
    assert call is not None
    assert call.tool == "core.run_code"
    assert call.tool_class == "read"
    assert call.status == "executed"
    assert call.result["value"]["stdout"] == "12\n"
    assert box is not None
    assert box.status == "stopped"
    assert box.product == "testprod"
    assert box.created_by == f"user:{person.user_id}"


async def _agent_token(core: Core, person: Person) -> str:
    """A third-party agent's token: a client registered with DCR, consented to by the person."""
    redirect = "http://127.0.0.1:9/callback"
    registered = await core.http.post(
        "/oauth/register",
        json={
            "client_name": "Sandbox agent",
            "redirect_uris": [redirect],
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert registered.status_code == 201, registered.text
    client_id = registered.json()["client_id"]
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "scope": "openid core.sandboxes:write",
        "state": "s",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    page = await person.browser.get("/oauth/authorize", params=query)
    assert page.status_code == 200, page.text[:300]
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)
    assert csrf
    allowed = await person.browser.post(
        "/oauth/consent",
        data={"query": urlencode(query), "decision": "allow", "csrf": csrf.group(1)},
    )
    assert allowed.status_code in (302, 303), allowed.text[:300]
    code = parse_qs(urlparse(allowed.headers["location"]).query)["code"][0]
    token = await core.http.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200, token.text
    return str(token.json()["access_token"])


async def test_network_access_is_refused_where_sandboxes_have_none(core: Core) -> None:
    """On the docker provider no sandbox gets a network: asking for one fails before anyone is
    asked to approve it, and an agent's token may not ask on the REST API at all."""
    person = await _member(core, "Sandbox Egress")
    org_id = str(person.org_id)
    principal = Principal(
        user_id=person.user_id,
        org_id=org_id,
        agent="testprod.offer_bot",
        client_id="kadr-web",
        scope="core.sandboxes:write",
    )
    asked = await core.rt.ai.tools.call(
        principal, "core.run_code", {"code": "print(1)", "egress": ["pypi.org"]}
    )
    assert asked.status == "error"
    assert "no network" in str(asked.message)
    async with core.rt.sessionmaker() as session:
        waiting = await session.scalar(
            select(func.count()).select_from(Approval).where(Approval.org_id == org_id)
        )
    assert waiting == 0

    refused = await core.http.post(
        f"{V1}/sandboxes/run",
        json={"code": "print(1)", "egress": ["pypi.org"]},
        headers=person.auth(),
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "CORE_SANDBOX_EGRESS_UNSUPPORTED"
    bad = await core.http.post(
        f"{V1}/sandboxes", json={"egress": ["https://pypi.org/simple"]}, headers=person.auth()
    )
    assert bad.status_code == 422, bad.text

    agent = {"Authorization": f"Bearer {await _agent_token(core, person)}", "X-Resana-Org": org_id}
    as_agent = await core.http.post(
        f"{V1}/sandboxes/run", json={"code": "print(1)", "egress": ["pypi.org"]}, headers=agent
    )
    assert as_agent.status_code == 403, as_agent.text
    assert "core.run_code" in as_agent.json()["detail"]


# ---- the opensandbox provider on a local OpenSandbox server -------------------------------------


def _server_command() -> list[str]:
    configured = os.environ.get("OPENSANDBOX_SERVER")
    if configured:
        return shlex.split(configured)
    if shutil.which("uvx") is None:
        pytest.skip("no OPENSANDBOX_SERVER and no uvx to run opensandbox-server")
    return ["uvx", "--python", "3.12", "--from", "opensandbox-server==1.3.0", "opensandbox-server"]


def _server_config(path: Path, port: int, key: str) -> None:
    execd = os.environ.get("OPENSANDBOX_EXECD_IMAGE", f"{MIRROR}/opensandbox/execd:v1.1.0")
    egress = os.environ.get("OPENSANDBOX_EGRESS_IMAGE", "opensandbox/egress:v1.1.7")
    ipv6 = Path("/proc/sys/net/ipv6").exists()
    path.write_text(
        f"""
[server]
host = "127.0.0.1"
port = {port}
api_key = "{key}"

[log]
level = "WARNING"

[runtime]
type = "docker"
execd_image = "{execd}"

[store]
type = "sqlite"
path = "{path.parent / "opensandbox.db"}"

[docker]
network_mode = "bridge"
port_range_min = 41000
port_range_max = 41999
publish_host = "127.0.0.1"
drop_capabilities = ["AUDIT_WRITE", "MKNOD", "NET_ADMIN", "NET_RAW", "SYS_ADMIN", "SYS_MODULE",
  "SYS_PTRACE", "SYS_TIME", "SYS_TTY_CONFIG"]
no_new_privileges = true
pids_limit = 512
seccomp_profile = ""

[ingress]
mode = "direct"

[egress]
image = "{egress}"
mode = "dns+nft"
disable_ipv6 = {"true" if ipv6 else "false"}
"""
    )


@pytest.fixture(scope="module")
async def opensandbox(tmp_path_factory: Any) -> AsyncIterator[ConnectionConfig]:
    """A real OpenSandbox server on a free local port, backed by the test engine's Docker."""
    command = _server_command()
    folder = tmp_path_factory.mktemp("opensandbox")
    port = free_port()
    key = secrets.token_urlsafe(24)
    config = folder / "server.toml"
    _server_config(config, port, key)
    log = (folder / "server.log").open("wb")
    process = await asyncio.create_subprocess_exec(
        *command, "--config", str(config), stdout=log, stderr=log
    )
    connection = ConnectionConfig(
        api_key=key, domain=f"127.0.0.1:{port}", protocol="http", disable_metrics=True
    )
    try:
        async with httpx.AsyncClient() as http:
            for _ in range(600):
                with contextlib.suppress(httpx.HTTPError):
                    ready = await http.get(
                        f"http://127.0.0.1:{port}/v1/sandboxes",
                        headers={"OPEN-SANDBOX-API-KEY": key},
                    )
                    if ready.status_code == 200:
                        break
                if process.returncode is not None:
                    break
                await asyncio.sleep(0.2)
            else:
                raise AssertionError("the OpenSandbox server did not start")
        if process.returncode is not None:
            text = await asyncio.to_thread((folder / "server.log").read_text)
            raise AssertionError(f"the OpenSandbox server exited: {text[-2000:]}")
        yield connection
    finally:
        manager = await SandboxManager.create(connection)
        with contextlib.suppress(Exception):
            left = await manager.list_sandbox_infos(SandboxFilter(page_size=100))
            for info in left.sandbox_infos:
                await manager.kill_sandbox(info.id)
        await manager.close()
        process.send_signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(process.wait(), 30)
        except TimeoutError:
            process.kill()
        log.close()


async def _bridge_gateway(core: Core) -> str:
    async with _engine(core) as engine:
        bridge = (await engine.get("/networks/bridge")).json()
    return str(bridge["IPAM"]["Config"][0]["Gateway"])


async def test_opensandbox_server_runs_locked_down_sandboxes(
    core: Core, opensandbox: ConnectionConfig
) -> None:
    person = await _member(core, "OpenSandbox Owner")
    org_id = str(person.org_id)
    settings = core.rt.settings.model_copy(
        update={
            "sandbox_provider": "opensandbox",
            "sandbox_domain": opensandbox.domain,
            "sandbox_api_key": SecretStr(str(opensandbox.api_key)),
            "sandbox_protocol": "http",
        }
    )
    boxes = Sandboxes(settings, core.rt.sessionmaker, build_provider(settings))
    owner = Owner(org_id, "testprod", "service:testprod", {"type": "service", "id": "testprod"})
    # something on the host the sandbox could reach if its network were open
    listener = await asyncio.start_server(lambda _r, w: w.close(), "0.0.0.0", free_port())
    port = listener.sockets[0].getsockname()[1]
    gateway = await _bridge_gateway(core)
    try:
        box = await boxes.create(owner, ttl_seconds=180)
        assert box.provider == "opensandbox"
        assert box.status == "running"
        manager = await SandboxManager.create(opensandbox)
        try:
            info = await manager.get_sandbox_info(str(box.provider_ref))
        finally:
            await manager.close()
        assert info.metadata[LABEL] == box.id

        await boxes.write(box.id, org_id, [FileIn("probe.py", PROBE.encode())], actor=owner.actor)
        result = await boxes.exec(
            box.id, org_id, ["python", "probe.py", f"{gateway}:{port}"], actor=owner.actor
        )
        assert result.exit_code == 0, result
        seen = json.loads(result.stdout)
        assert seen["uid"] == 65534
        assert seen["no_new_privs"] == "1"
        assert seen["seccomp"] == "2"
        assert seen["connect"] != "open"
        assert seen["dns"] != "resolved"
        assert seen["workspace"] == "fine"

        await boxes.write(box.id, org_id, [FileIn("data/x.bin", b"\x00\x01ok")], actor=owner.actor)
        path, data = await boxes.read(box.id, org_id, "data/x.bin")
        assert (path, data) == ("/workspace/data/x.bin", b"\x00\x01ok")

        slow = await boxes.exec(box.id, org_id, ["sleep", "30"], actor=owner.actor, seconds=2)
        assert slow.timed_out is True
        assert slow.exit_code == 137
        assert slow.duration < 8

        stopped = await boxes.stop(box.id, org_id, actor=owner.actor)
        assert stopped.status == "stopped"
        with pytest.raises(ProblemError) as gone:
            await boxes.exec(box.id, org_id, ["true"], actor=owner.actor)
        assert gone.value.status == 410

        once = await boxes.run_code(
            owner,
            language="python",
            code="open('o.txt', 'w').write('hi')\nprint(6 * 7)",
            outputs=["o.txt"],
        )
        assert once["exit_code"] == 0
        assert once["stdout"] == "42\n"
        assert once["outputs"][0]["content"] == "hi"

        # the same server and image without Core's policy reach the host: the deny above is real
        control = await OsbSandbox.create(
            settings.sandbox_image,
            timeout=timedelta(seconds=120),
            ready_timeout=timedelta(seconds=120),
            connection_config=opensandbox,
        )
        try:
            await control.files.write_file("/tmp/probe.py", PROBE)  # noqa: S108
            open_run = await control.commands.run(
                f"python /tmp/probe.py {gateway}:{port}",
                opts=RunCommandOpts(timeout=timedelta(seconds=30), working_directory="/tmp"),  # noqa: S108
            )
            seen_open = json.loads("".join(m.text for m in open_run.logs.stdout))
            assert seen_open["connect"] == "open"
        finally:
            await control.kill()
            await control.close()
    finally:
        listener.close()
        await boxes.close()


GREETING = b"hello from the host"
CONNECT = (
    "import socket\n"
    "try:\n"
    "    print('open:' + socket.create_connection(('{host}', {port}), 5).recv(64).decode())\n"
    "except OSError as exc:\n"
    "    print('closed:' + type(exc).__name__)\n"
)


@pytest.fixture
async def osb_core(core: Core, opensandbox: ConnectionConfig) -> AsyncIterator[Runtime]:
    """A second Core process's runtime, on the same database, whose sandboxes are on the local
    OpenSandbox server and may be let out to the Docker bridge's gateway (the host)."""
    settings = core.rt.settings.model_copy(
        update={
            "sandbox_provider": "opensandbox",
            "sandbox_domain": opensandbox.domain,
            "sandbox_api_key": SecretStr(str(opensandbox.api_key)),
            "sandbox_protocol": "http",
            "sandbox_egress_allow": [await _bridge_gateway(core)],
        }
    )
    rt = Runtime.build(settings)
    await rt.start()
    try:
        yield rt
    finally:
        await rt.stop()


async def _greeter() -> asyncio.Server:
    async def greet(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(GREETING)
        await writer.drain()
        writer.close()

    return await asyncio.start_server(greet, "0.0.0.0", free_port())


async def test_network_access_makes_run_code_outward_and_waits_for_a_person(
    core: Core, osb_core: Runtime
) -> None:
    person = await _member(core, "Sandbox Network")
    org_id = str(person.org_id)
    gateway = await _bridge_gateway(core)
    listener = await _greeter()
    port = listener.sockets[0].getsockname()[1]
    code = CONNECT.format(host=gateway, port=port)
    principal = Principal(
        user_id=person.user_id,
        org_id=org_id,
        agent="testprod.offer_bot",
        client_id="kadr-web",
        scope="core.sandboxes:write",
        product="testprod",
    )
    tools = osb_core.ai.tools
    try:
        # no network asked: a read, run at once, and the host stays out of reach
        closed = await tools.call(principal, "core.run_code", {"code": code})
        assert (closed.status, closed.tool_class) == ("ok", "read"), closed
        assert closed.result["stdout"].startswith("closed:")

        # a host outside CORE_SANDBOX_EGRESS_ALLOW fails before anyone is asked
        elsewhere = await tools.call(
            principal, "core.run_code", {"code": code, "egress": ["203.0.113.9"]}
        )
        assert elsewhere.status == "error"
        assert "may not reach 203.0.113.9/32" in str(elsewhere.message)

        # the allowed host: an outward call that waits for the person
        args = {"code": code, "egress": [gateway]}
        waiting = await tools.call(principal, "core.run_code", args)
        assert (waiting.status, waiting.tool_class) == ("pending_approval", "outward"), waiting
        async with core.rt.sessionmaker() as session:
            approval = await session.get(Approval, waiting.approval_id)
            call = await session.get(AgentToolCall, waiting.tool_call_id)
            ran = await session.scalar(
                select(func.count()).select_from(Sandbox).where(Sandbox.org_id == org_id)
            )
        assert approval is not None
        assert approval.action_class == "outward"
        assert approval.payload["egress"] == [gateway]
        assert call is not None
        assert (call.tool_class, call.status) == ("outward", "pending_approval")
        assert ran == 1  # only the read above: nothing ran with a network yet

        decided = await core.http.post(
            f"{V1}/approvals/{waiting.approval_id}/decision",
            json={"decision": "approve"},
            headers=person.auth(),
        )
        assert decided.status_code == 200, decided.text
        opened = await tools.call(principal, "core.run_code", args)
        assert (opened.status, opened.tool_class) == ("ok", "outward"), opened
        assert opened.result["stdout"] == f"open:{GREETING.decode()}\n"
        async with core.rt.sessionmaker() as session:
            box = await session.scalar(
                select(Sandbox)
                .where(Sandbox.org_id == org_id)
                .order_by(Sandbox.created_at.desc())
                .limit(1)
            )
            ledger = await session.scalar(
                select(func.count())
                .select_from(LedgerEntry)
                .where(LedgerEntry.org_id == org_id, LedgerEntry.action == "core.run_code")
            )
        assert box is not None
        assert box.limits["egress"] == [f"{gateway}/32"]
        assert box.status == "stopped"
        assert ledger == 1  # the outward call that ran, not the read

        # a playbook that asks for the network waits for the person the same way
        worker = AgentWorker(osb_core, worker_id=f"test-{secrets.token_hex(3)}", concurrency=1)
        stop = asyncio.Event()
        task = asyncio.create_task(worker.run(stop))
        try:
            started = await core.http.post(
                f"{V1}/agents/runs",
                json={
                    "agent": "testprod.offer_bot",
                    "playbook": "read_from",
                    "inputs": {"host": gateway, "port": port},
                },
                headers=person.auth(),
            )
            assert started.status_code == 201, started.text
            run_id = started.json()["id"]
            run = await _run_until(core, person, run_id, {"awaiting_approval"})
            pending = (
                await core.http.get(
                    f"{V1}/approvals",
                    params={"run_id": run_id, "status": "pending"},
                    headers=person.auth(),
                )
            ).json()["items"]
            assert [(a["tool"], a["tool_class"]) for a in pending] == [("run_code", "outward")]
            assert pending[0]["can_decide"] is True
            decided = await core.http.post(
                f"{V1}/approvals/{pending[0]['id']}/decision",
                json={"decision": "approve"},
                headers=person.auth(),
            )
            assert decided.status_code == 200, decided.text
            run = await _run_until(core, person, run_id, {"succeeded", "failed"})
            assert run["status"] == "succeeded", run
            results = [s["payload"] for s in run["step_list"] if s["kind"] == "tool_result"]
            assert results[-1]["tool_class"] == "outward"
            assert results[-1]["outcome"]["result"]["stdout"] == f"{GREETING.decode()}\n"
        finally:
            stop.set()
            await asyncio.wait_for(task, 60)
    finally:
        listener.close()


async def _run_until(
    core: Core, person: Person, run_id: str, statuses: set[str], seconds: float = 120
) -> dict[str, Any]:
    async with asyncio.timeout(seconds):
        while True:
            response = await core.http.get(f"{V1}/agents/runs/{run_id}", headers=person.auth())
            run = dict(response.json())
            if run["status"] in statuses:
                return run
            await asyncio.sleep(0.3)
