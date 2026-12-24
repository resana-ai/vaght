"""Sandboxes on an OpenSandbox server (``CORE_SANDBOX_DOMAIN``), through its official SDK.

The server owns isolation (its runtime, seccomp, dropped capabilities and pids limit are server
configuration; its egress sidecar must run ``mode = "dns+nft"``, since ``dns`` alone filters names
but lets connections to addresses through). Core asks it for:

- a default-deny egress policy: no network at all, unless the sandbox is created with an
  egress list (hosts within ``CORE_SANDBOX_EGRESS_ALLOW``; the service checks), and then only
  those hosts;
- CPU and memory limits, and the sandbox's lifetime (the server kills it when it ends);
- commands run as ``nobody`` in ``/workspace`` with a timeout, output capped as it streams, and
  the whole sandbox killed if a command outlives its timeout.
"""

import asyncio
import shlex
import time
from datetime import timedelta

import structlog
from opensandbox import Sandbox, SandboxManager
from opensandbox.config import ConnectionConfig
from opensandbox.exceptions import SandboxApiException, SandboxException
from opensandbox.models.execd import (
    ExecutionHandlers,
    ExecutionInit,
    OutputMessage,
    RunCommandOpts,
)
from opensandbox.models.filesystem import WriteEntry
from opensandbox.models.sandboxes import NetworkPolicy, NetworkRule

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

NOBODY = 65534
KILL_GRACE = 5.0
NOT_FOUND = 404
SIGKILLED = 137


class _Capture:
    """Collects streamed output up to a cap and interrupts the command once it passes it."""

    def __init__(self, sandbox: Sandbox, cap: int) -> None:
        self.sandbox = sandbox
        self.cap = cap
        self.streams: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
        self.execution_id: str | None = None
        self.over = False

    async def on_init(self, init: ExecutionInit) -> None:
        self.execution_id = init.id

    async def _add(self, name: str, message: OutputMessage) -> None:
        kept = self.streams[name]
        data = f"{message.text}\n".encode()
        room = self.cap + 1 - len(kept)
        if room > 0:
            kept.extend(data[:room])
        if len(kept) > self.cap and not self.over:
            self.over = True
            if self.execution_id:
                try:
                    await self.sandbox.commands.interrupt(self.execution_id)
                except SandboxException as exc:
                    log.warning("sandbox.interrupt_failed", error=str(exc)[:200])

    async def on_stdout(self, message: OutputMessage) -> None:
        await self._add("stdout", message)

    async def on_stderr(self, message: OutputMessage) -> None:
        await self._add("stderr", message)

    def handlers(self) -> ExecutionHandlers:
        return ExecutionHandlers(
            on_init=self.on_init,
            on_stdout=self.on_stdout,
            on_stderr=self.on_stderr,
            skip_accumulation=True,
        )


def _gone(exc: SandboxException) -> bool:
    return isinstance(exc, SandboxApiException) and exc.status_code == NOT_FOUND


class OpenSandboxProvider:
    name = "opensandbox"
    egress = True

    def __init__(
        self,
        *,
        domain: str,
        api_key: str,
        protocol: str = "https",
        ready_seconds: float = 120.0,
    ) -> None:
        self._config = ConnectionConfig(
            api_key=api_key or None,
            domain=domain,
            protocol=protocol,
            request_timeout=timedelta(seconds=30),
            user_agent="resana-core",
            disable_metrics=True,
        )
        self._ready = timedelta(seconds=ready_seconds)
        self._open: dict[str, Sandbox] = {}
        self._manager: SandboxManager | None = None

    async def _sandbox(self, ref: str) -> Sandbox:
        sandbox = self._open.get(ref)
        if sandbox is not None:
            return sandbox
        try:
            sandbox = await Sandbox.connect(
                ref,
                connection_config=self._config,
                connect_timeout=self._ready,
                skip_health_check=True,
            )
        except SandboxException as exc:
            if _gone(exc):
                raise SandboxGoneError("the sandbox is no longer running") from exc
            raise SandboxError(f"the sandbox server did not answer: {exc}") from exc
        self._open[ref] = sandbox
        return sandbox

    async def create(self, spec: Spec) -> str:
        limits = spec.limits
        policy = NetworkPolicy(
            default_action="deny",
            egress=[NetworkRule(action="allow", target=host) for host in spec.egress],
        )
        try:
            sandbox = await Sandbox.create(
                spec.image,
                timeout=timedelta(seconds=spec.ttl_seconds),
                ready_timeout=self._ready,
                env={"HOME": WORKSPACE, "PYTHONDONTWRITEBYTECODE": "1", **spec.env},
                metadata={LABEL: spec.sandbox_id, LABEL_ORG: spec.org_id},
                resource={"cpu": f"{limits.cpus:g}", "memory": f"{limits.memory_mb}Mi"},
                network_policy=policy,
                connection_config=self._config,
            )
        except SandboxException as exc:
            raise SandboxError(f"the sandbox could not be created: {exc}") from exc
        self._open[sandbox.id] = sandbox
        try:
            await sandbox.files.create_directories([WriteEntry(path=WORKSPACE, mode=777)])
        except SandboxException as exc:
            await self.destroy(sandbox.id)
            raise SandboxError(f"the sandbox workspace could not be made: {exc}") from exc
        return str(sandbox.id)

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
        sandbox = await self._sandbox(ref)
        capture = _Capture(sandbox, max_output)
        opts = RunCommandOpts(
            working_directory=cwd,
            timeout=timedelta(seconds=seconds),
            uid=NOBODY,
            gid=NOBODY,
            envs=env or None,
        )
        started = time.monotonic()
        killed = False
        execution = None
        try:
            async with asyncio.timeout(seconds + KILL_GRACE):
                # shell text: the execd releases in use take no argv lists
                execution = await sandbox.commands.run(
                    shlex.join(argv), opts=opts, handlers=capture.handlers()
                )
        except TimeoutError:
            killed = True
        except SandboxException as exc:
            if _gone(exc):
                self._open.pop(ref, None)
                raise SandboxGoneError("the sandbox is no longer running") from exc
            raise SandboxError(f"the command failed to run: {exc}") from exc
        duration = time.monotonic() - started
        if killed:
            log.warning("sandbox.exec_overran", ref=ref[:12], seconds=seconds)
            await self.destroy(ref)
        exit_code = execution.exit_code if execution is not None else None
        stdout, cut_out = clip(bytes(capture.streams["stdout"]), max_output)
        stderr, cut_err = clip(bytes(capture.streams["stderr"]), max_output)
        error = execution.error if execution is not None else None
        trace = " ".join(error.traceback or []) if error is not None else ""
        if (exit_code is None or exit_code < 0) and "signal: killed" in trace:
            exit_code = SIGKILLED  # what a shell reports for a killed command, as on docker
        elif exit_code is None and trace and not stderr and not capture.over:
            stderr = trace[:max_output]
        timed_out = killed or (
            exit_code == SIGKILLED and not capture.over and duration >= seconds - 0.5
        )
        return ExecResult(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration=duration,
            timed_out=timed_out,
            sandbox_killed=killed,
            truncated=cut_out or cut_err or capture.over,
        )

    async def write_file(self, ref: str, path: str, data: bytes) -> None:
        sandbox = await self._sandbox(ref)
        folder = path.rsplit("/", 1)[0]
        try:
            if folder != WORKSPACE:
                await sandbox.files.create_directories([WriteEntry(path=folder, mode=777)])
            await sandbox.files.write_file(path, data, mode=666)
        except SandboxException as exc:
            raise SandboxFileError(f"the file could not be written: {exc}") from exc

    async def read_file(self, ref: str, path: str, max_bytes: int) -> bytes:
        sandbox = await self._sandbox(ref)
        try:
            info = (await sandbox.files.get_file_info([path])).get(path)
        except SandboxException as exc:
            if _gone(exc):
                raise SandboxFileError("there is no such file") from exc
            raise SandboxFileError(f"the file could not be read: {exc}") from exc
        if info is None or info.entry_type != "file":
            raise SandboxFileError("there is no such file")
        if info.size > max_bytes:
            raise SandboxFileError(f"the file is larger than {max_bytes} bytes")
        try:
            return await sandbox.files.read_bytes(path)
        except SandboxException as exc:
            raise SandboxFileError(f"the file could not be read: {exc}") from exc

    async def destroy(self, ref: str) -> None:
        sandbox = self._open.pop(ref, None)
        try:
            if self._manager is None:
                self._manager = await SandboxManager.create(self._config)
            await self._manager.kill_sandbox(ref)
        except SandboxException as exc:
            if not _gone(exc):
                raise SandboxError(f"the sandbox could not be removed: {exc}") from exc
        finally:
            if sandbox is not None:
                await sandbox.close()

    async def close(self) -> None:
        for sandbox in list(self._open.values()):
            await sandbox.close()
        self._open.clear()
        if self._manager is not None:
            await self._manager.close()
            self._manager = None
