"""Sandboxes as hardened containers on a Docker Engine, spoken to over its HTTP API.

Every sandbox container:

- has no network (``NetworkMode: none``), ever: this provider takes no egress allowlist, since
  the engine alone cannot hold a container to a list of hosts; a read-only root filesystem, with
  only ``/workspace`` and ``/tmp`` writable, as size-capped tmpfs mounts;
- runs as ``nobody`` (65534) with every capability dropped, ``no-new-privileges`` and the
  engine's seccomp profile (Core refuses to start sandboxes on an engine without seccomp);
- has CPU, memory (no swap), pids and open-file limits, and gVisor's ``runsc`` runtime when the
  engine offers it (or the one ``CORE_SANDBOX_RUNTIME`` names);
- removes itself when its lifetime ends: its only process is ``sleep <ttl>`` and the container
  is created with ``AutoRemove``, so it goes away even if Core is down;
- runs every command under ``timeout -s KILL`` (its whole process group is killed), and Core
  kills the whole container if a command is still running a few seconds after that (a command
  that stops its timer, for one). A process a command deliberately detaches lives on inside the
  sandbox's limits until the sandbox ends, like any background job.

Files move through ``exec`` (base64 in the command line) because the engine's archive API
cannot write into tmpfs mounts.
"""

import asyncio
import base64
import posixpath
import struct
import time
from typing import Any

import httpx
import structlog

from resana_core.sandbox.base import (
    LABEL,
    LABEL_ORG,
    WORKSPACE,
    ExecResult,
    SandboxError,
    SandboxFileError,
    SandboxGoneError,
    Spec,
    clip,
)

log = structlog.get_logger(__name__)

NOBODY = "65534:65534"
MIB = 1024 * 1024
KILL_GRACE = 5.0  # after a command's own timeout, seconds before the container is killed
CHUNK = 72 * 1024  # raw bytes per write exec (96 KiB of base64, under the kernel's 128 KiB/arg)
NO_FILE = 3
TOO_LARGE = 4
READ_SCRIPT = (
    'test -f "$1" || exit 3; s=$(wc -c < "$1"); '
    '[ "$s" -le "$2" ] || { echo "$s"; exit 4; }; base64 "$1"'
)


def _client(host: str) -> httpx.AsyncClient:
    timeout = httpx.Timeout(30.0, read=60.0)
    if host.startswith("unix://"):
        transport = httpx.AsyncHTTPTransport(uds=host.removeprefix("unix://"))
        return httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=timeout)
    if host.startswith("tcp://"):
        return httpx.AsyncClient(base_url=f"http://{host.removeprefix('tcp://')}", timeout=timeout)
    return httpx.AsyncClient(base_url=host, timeout=timeout)


def _image_ref(image: str) -> tuple[str, str]:
    name, sep, tag = image.rpartition(":")
    if not sep or "/" in tag:
        return image, "latest"
    return name, tag


def demux(buffer: bytearray, out: dict[int, bytearray], seen: dict[int, int], cap: int) -> None:
    """Move whole frames of Docker's multiplexed stream from ``buffer`` into ``out``, keeping at
    most ``cap + 1`` bytes per stream and counting the rest in ``seen``."""
    while len(buffer) >= 8:
        kind = buffer[0]
        size = struct.unpack(">I", buffer[4:8])[0]
        if len(buffer) < 8 + size:
            return
        payload = bytes(buffer[8 : 8 + size])
        del buffer[: 8 + size]
        stream = 2 if kind == 2 else 1
        seen[stream] = seen.get(stream, 0) + len(payload)
        kept = out.setdefault(stream, bytearray())
        room = cap + 1 - len(kept)
        if room > 0:
            kept.extend(payload[:room])


class DockerProvider:
    name = "docker"
    egress = False

    def __init__(self, host: str, *, runtime: str | None = None) -> None:
        self._http = _client(host)
        self._runtime_setting = runtime
        self._runtime: str | None = None
        self._checked = False
        self._lock = asyncio.Lock()

    async def _check(self) -> None:
        """Fail closed on an engine without seccomp; pick gVisor when it is there."""
        if self._checked:
            return
        async with self._lock:
            if self._checked:
                return
            try:
                info = (await self._http.get("/info")).raise_for_status().json()
            except httpx.HTTPError as exc:
                raise SandboxError(f"the Docker engine is not reachable: {exc}") from exc
            options = " ".join(info.get("SecurityOptions") or [])
            if "seccomp" not in options:
                raise SandboxError("the Docker engine has no seccomp; sandboxes are refused")
            runtimes = set((info.get("Runtimes") or {}).keys())
            if self._runtime_setting:
                if self._runtime_setting not in runtimes:
                    raise SandboxError(f"the Docker engine has no {self._runtime_setting} runtime")
                self._runtime = self._runtime_setting
            elif "runsc" in runtimes:
                self._runtime = "runsc"
            self._checked = True
            log.info("sandbox.docker_ready", runtime=self._runtime or "default")

    async def _pull(self, image: str) -> None:
        name, tag = _image_ref(image)
        async with self._http.stream(
            "POST",
            "/images/create",
            params={"fromImage": name, "tag": tag},
            timeout=httpx.Timeout(30.0, read=600.0),
        ) as response:
            async for _ in response.aiter_bytes():
                pass
        if response.status_code >= 400:
            raise SandboxError(f"the image {image} could not be pulled")
        found = await self._http.get(f"/images/{image}/json")
        if found.status_code != 200:
            raise SandboxError(f"the image {image} could not be pulled")

    def _body(self, spec: Spec) -> dict[str, Any]:
        limits = spec.limits
        env = {
            "HOME": WORKSPACE,
            "TMPDIR": "/tmp",  # noqa: S108 - the sandbox's own tmpfs
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            **spec.env,
        }
        host: dict[str, Any] = {
            "NetworkMode": "none",
            "ReadonlyRootfs": True,
            "Tmpfs": {
                WORKSPACE: f"rw,nosuid,nodev,size={limits.disk_mb}m,uid=65534,gid=65534,mode=0700",
                "/tmp": f"rw,nosuid,nodev,noexec,size={limits.disk_mb}m,mode=1777",  # noqa: S108
            },
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "NanoCpus": int(limits.cpus * 1_000_000_000),
            "Memory": limits.memory_mb * MIB,
            "MemorySwap": limits.memory_mb * MIB,
            "PidsLimit": limits.pids,
            "Ulimits": [
                {"Name": "nofile", "Soft": 1024, "Hard": 1024},
                {"Name": "core", "Soft": 0, "Hard": 0},
            ],
            "Init": True,
            "AutoRemove": True,
            "IpcMode": "private",
            "Privileged": False,
        }
        if self._runtime:
            host["Runtime"] = self._runtime
        return {
            "Image": spec.image,
            "Entrypoint": ["sleep"],
            "Cmd": [str(spec.ttl_seconds)],
            "User": NOBODY,
            "WorkingDir": WORKSPACE,
            "Env": [f"{k}={v}" for k, v in env.items()],
            "Labels": {LABEL: spec.sandbox_id, LABEL_ORG: spec.org_id},
            "NetworkDisabled": True,
            "StopSignal": "SIGKILL",
            "StopTimeout": 1,
            "HostConfig": host,
        }

    async def create(self, spec: Spec) -> str:
        if spec.egress:
            raise SandboxError("docker sandboxes have no network; egress needs opensandbox")
        await self._check()
        name = f"resana-{spec.sandbox_id.lower().replace('_', '-')}"
        body = self._body(spec)
        try:
            response = await self._http.post("/containers/create", params={"name": name}, json=body)
            if response.status_code == 404:
                await self._pull(spec.image)
                response = await self._http.post(
                    "/containers/create", params={"name": name}, json=body
                )
            if response.status_code >= 400:
                raise SandboxError(f"the sandbox could not be created: {response.text[:300]}")
            ref = str(response.json()["Id"])
            started = await self._http.post(f"/containers/{ref}/start")
        except httpx.HTTPError as exc:
            raise SandboxError(f"the Docker engine did not answer: {exc}") from exc
        if started.status_code >= 400:
            await self.destroy(ref)
            raise SandboxError(f"the sandbox could not be started: {started.text[:300]}")
        return ref

    async def exec(
        self,
        ref: str,
        argv: list[str],
        *,
        seconds: int,
        max_output: int,
        cwd: str = WORKSPACE,
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        command = ["timeout", "-s", "KILL", str(seconds), *argv]
        try:
            created = await self._http.post(
                f"/containers/{ref}/exec",
                json={
                    "Cmd": command,
                    "AttachStdout": True,
                    "AttachStderr": True,
                    "WorkingDir": cwd,
                    "User": NOBODY,
                    "Env": [f"{k}={v}" for k, v in (env or {}).items()],
                },
            )
        except httpx.HTTPError as exc:
            raise SandboxError(f"the Docker engine did not answer: {exc}") from exc
        if created.status_code in (404, 409):
            raise SandboxGoneError("the sandbox is no longer running")
        if created.status_code >= 400:
            raise SandboxError(f"the command could not start: {created.text[:300]}")
        exec_id = str(created.json()["Id"])
        out: dict[int, bytearray] = {}
        seen: dict[int, int] = {}
        buffer = bytearray()
        started = time.monotonic()
        killed = False
        try:
            async with asyncio.timeout(seconds + KILL_GRACE):
                async with self._http.stream(
                    "POST",
                    f"/exec/{exec_id}/start",
                    json={"Detach": False, "Tty": False},
                    timeout=httpx.Timeout(30.0, read=None),
                ) as response:
                    if response.status_code in (404, 409):
                        raise SandboxGoneError("the sandbox is no longer running")
                    async for chunk in response.aiter_raw():
                        buffer.extend(chunk)
                        demux(buffer, out, seen, max_output)
        except TimeoutError:
            killed = True
        except httpx.HTTPError as exc:
            raise SandboxError(f"the command's output was cut off: {exc}") from exc
        duration = time.monotonic() - started
        if killed:
            # the command outlived its own kill: the whole sandbox goes
            log.warning("sandbox.exec_overran", ref=ref[:12], seconds=seconds)
            await self.destroy(ref)
            exit_code: int | None = None
        else:
            inspect = await self._http.get(f"/exec/{exec_id}/json")
            exit_code = inspect.json().get("ExitCode") if inspect.status_code == 200 else None
        stdout, cut_out = clip(bytes(out.get(1, b"")), max_output)
        stderr, cut_err = clip(bytes(out.get(2, b"")), max_output)
        timed_out = killed or (exit_code == 137 and duration >= seconds - 0.5)
        return ExecResult(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration=duration,
            timed_out=timed_out,
            sandbox_killed=killed,
            truncated=cut_out or cut_err,
        )

    async def _run(self, ref: str, argv: list[str], *, max_output: int) -> ExecResult:
        return await self.exec(ref, argv, seconds=60, max_output=max_output, cwd=WORKSPACE)

    async def write_file(self, ref: str, path: str, data: bytes) -> None:
        folder = posixpath.dirname(path)
        result = await self._run(
            ref, ["sh", "-c", 'mkdir -p "$1" && : > "$2"', "sh", folder, path], max_output=4096
        )
        if result.exit_code != 0:
            raise SandboxFileError(result.stderr.strip()[:300] or "the file could not be written")
        for start in range(0, len(data), CHUNK):
            encoded = base64.b64encode(data[start : start + CHUNK]).decode()
            result = await self._run(
                ref,
                ["sh", "-c", 'printf %s "$1" | base64 -d >> "$2"', "sh", encoded, path],
                max_output=4096,
            )
            if result.exit_code != 0:
                raise SandboxFileError(
                    result.stderr.strip()[:300] or "the file could not be written"
                )

    async def read_file(self, ref: str, path: str, max_bytes: int) -> bytes:
        result = await self._run(
            ref,
            ["sh", "-c", READ_SCRIPT, "sh", path, str(max_bytes)],
            max_output=(max_bytes * 4) // 3 + max_bytes // 38 + 1024,
        )
        if result.exit_code == NO_FILE:
            raise SandboxFileError("there is no such file")
        if result.exit_code == TOO_LARGE:
            raise SandboxFileError(f"the file is larger than {max_bytes} bytes")
        if result.exit_code != 0 or result.truncated:
            raise SandboxFileError(result.stderr.strip()[:300] or "the file could not be read")
        return base64.b64decode("".join(result.stdout.split()))

    async def destroy(self, ref: str) -> None:
        try:
            response = await self._http.delete(
                f"/containers/{ref}", params={"force": "true", "v": "true"}
            )
        except httpx.HTTPError as exc:
            raise SandboxError(f"the Docker engine did not answer: {exc}") from exc
        if response.status_code not in (204, 404, 409):
            raise SandboxError(f"the sandbox could not be removed: {response.text[:300]}")

    async def close(self) -> None:
        await self._http.aclose()
