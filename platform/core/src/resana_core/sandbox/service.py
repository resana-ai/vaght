"""Sandboxes for an organization: create, run commands, move files, stop, and the reaper.

Each sandbox is a row in ``platform.sandboxes`` and a machine at the provider. Rows are written in
short transactions around the provider calls, never across them. The provider ends a sandbox
by itself when its lifetime is over (even if Core is down); the scheduler's reaper then closes
the row and meters it.

Limits:

- at most ``CORE_SANDBOX_MAX_PER_ORG`` live sandboxes per organization;
- ``sandbox_seconds`` per org x product and month (a sandbox's whole lifetime, metered when it
  ends): the plan's ``sandbox_seconds_month`` limit, else ``CORE_SANDBOX_MONTHLY_SECONDS``;
- CPU, memory, pids and disk from settings; a caller may ask for less, never more;
- commands run at most ``CORE_SANDBOX_EXEC_TIMEOUT_SECONDS`` and never past the sandbox's end;
- no network, unless the sandbox is created with ``egress``: hosts within
  ``CORE_SANDBOX_EGRESS_ALLOW``, on a provider that can hold a sandbox to them (opensandbox).
"""

import base64
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from resana_core import audit
from resana_core.ai.config import AiLayerSettings
from resana_core.ai.metrics import SANDBOX_EXECS, SANDBOX_LIVE, SANDBOX_SECONDS
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.kit.ids import new_id
from resana_core.models import Sandbox
from resana_core.sandbox.base import (
    WORKSPACE,
    ExecResult,
    Limits,
    Provider,
    SandboxError,
    SandboxFileError,
    SandboxGoneError,
    Spec,
    egress_allowed,
    egress_host,
    workspace_path,
)
from resana_core.services import billing

log = structlog.get_logger(__name__)

STARTING = "starting"
RUNNING = "running"
LIVE = (STARTING, RUNNING)
UNIT = "sandbox_seconds"
LIMIT_KEY = "sandbox_seconds_month"
START_GRACE = timedelta(minutes=5)  # a row still starting after this is given up
MAX_ENV = 50
MAX_EGRESS = 20
RUNNERS = {"python": ("main.py", ["python", "main.py"]), "shell": ("main.sh", ["sh", "main.sh"])}


def build_provider(settings: AiLayerSettings) -> Provider | None:
    if settings.sandbox_provider == "docker":
        from resana_core.sandbox.docker import DockerProvider

        return DockerProvider(settings.sandbox_docker_host, runtime=settings.sandbox_runtime)
    if settings.sandbox_provider == "opensandbox":
        if not settings.sandbox_domain:
            raise ValueError("CORE_SANDBOX_DOMAIN must name the OpenSandbox server")
        from resana_core.sandbox.opensandbox import OpenSandboxProvider

        return OpenSandboxProvider(
            domain=settings.sandbox_domain,
            api_key=settings.sandbox_api_key.get_secret_value(),
            protocol=settings.sandbox_protocol,
            ready_seconds=settings.sandbox_ready_seconds,
        )
    return None


@dataclass(frozen=True, slots=True)
class Owner:
    """Who a sandbox is for and who asked: a person, a product service or an agent run."""

    org_id: str
    product: str
    created_by: str  # "user:<id>" or "service:<product>"
    actor: dict[str, Any] = field(default_factory=dict)
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class FileIn:
    path: str
    data: bytes


def view(row: Sandbox) -> dict[str, Any]:
    return {
        "id": row.id,
        "org_id": row.org_id,
        "product": row.product,
        "provider": row.provider,
        "image": row.image,
        "status": row.status,
        "run_id": row.run_id,
        "limits": row.limits,
        "egress": list(row.limits.get("egress") or []),
        "exec_count": row.exec_count,
        "seconds_used": round(row.seconds_used, 3),
        "expires_at": row.expires_at.isoformat(),
        "created_at": row.created_at.isoformat(),
        "stopped_at": row.stopped_at.isoformat() if row.stopped_at else None,
    }


def file_view(path: str, data: bytes) -> dict[str, Any]:
    try:
        return {"path": path, "size": len(data), "encoding": "utf-8", "content": data.decode()}
    except UnicodeDecodeError:
        return {
            "path": path,
            "size": len(data),
            "encoding": "base64",
            "content": base64.b64encode(data).decode(),
        }


def command_argv(command: str | list[str]) -> list[str]:
    if isinstance(command, str):
        if not command.strip():
            raise invalid("the command is empty", field="command")
        return ["sh", "-c", command]
    argv = [str(a) for a in command]
    if not argv or not argv[0]:
        raise invalid("the command is empty", field="command")
    return argv


def _unavailable(exc: Exception) -> ProblemError:
    return ProblemError(503, "sandbox_unavailable", f"the sandbox service failed: {exc}"[:400])


class Sandboxes:
    def __init__(
        self,
        settings: AiLayerSettings,
        sessionmaker: async_sessionmaker[AsyncSession],
        provider: Provider | None,
    ) -> None:
        self.settings = settings
        self.sessionmaker = sessionmaker
        self.provider = provider

    @property
    def available(self) -> bool:
        return self.provider is not None

    def _provider(self) -> Provider:
        if self.provider is None:
            raise ProblemError(503, "sandboxes_disabled", "sandboxes are not set up on this Core")
        return self.provider

    # ---- limits ----------------------------------------------------------------------------------

    def limits(self, asked: dict[str, Any] | None = None) -> Limits:
        s = self.settings
        asked = asked or {}

        def lower(name: str, cap: float) -> float:
            value = asked.get(name)
            return cap if value is None else max(0.0, min(float(value), cap))

        return Limits(
            cpus=max(0.1, lower("cpus", s.sandbox_cpus)),
            memory_mb=max(32, int(lower("memory_mb", s.sandbox_memory_mb))),
            pids=max(16, int(lower("pids", s.sandbox_pids))),
            disk_mb=max(1, int(lower("disk_mb", s.sandbox_tmpfs_mb))),
        )

    def image(self, asked: str | None) -> str:
        if not asked or asked == self.settings.sandbox_image:
            return self.settings.sandbox_image
        if asked not in self.settings.sandbox_images:
            raise invalid("that image is not offered for sandboxes", field="image")
        return asked

    def check_egress(self, asked: list[str] | None) -> list[str]:
        """The hosts a sandbox asks to reach, checked: within ``CORE_SANDBOX_EGRESS_ALLOW`` and on
        a provider that can hold it to them. Empty means no network."""
        if not asked:
            return []
        if not isinstance(asked, list) or len(asked) > MAX_EGRESS:
            raise invalid(f"egress takes a list of up to {MAX_EGRESS} hosts", field="egress")
        hosts: list[str] = []
        for raw in asked:
            try:
                host = egress_host(str(raw))
            except ValueError as exc:
                raise invalid(str(exc), field="egress") from exc
            if host not in hosts:
                hosts.append(host)
        if not self._provider().egress:
            raise ProblemError(
                422,
                "sandbox_egress_unsupported",
                "sandboxes on this Core have no network; none can be let out",
            )
        refused = [h for h in hosts if not egress_allowed(h, self.settings.sandbox_egress_allow)]
        if refused:
            raise invalid(
                f"sandboxes may not reach {', '.join(refused)} on this Core", field="egress"
            )
        return hosts

    async def quota(self, session: AsyncSession, org_id: str, product: str) -> dict[str, Any]:
        """The month's sandbox seconds: metered ones plus what live sandboxes have used so far."""
        cap = await billing.limit(session, org_id, product, LIMIT_KEY)
        if cap is None:
            cap = self.settings.sandbox_monthly_seconds
        used = (await billing.usage(session, org_id, product)).get(UNIT, 0)
        now = datetime.now(UTC)
        live = (
            await session.scalars(
                select(Sandbox.created_at).where(
                    Sandbox.org_id == org_id,
                    Sandbox.product == product,
                    Sandbox.status.in_(LIVE),
                )
            )
        ).all()
        running = sum(max(0.0, (now - created).total_seconds()) for created in live)
        return {"unit": UNIT, "limit": cap, "used": used + math.ceil(running)}

    async def _check_quota(self, session: AsyncSession, org_id: str, product: str) -> None:
        q = await self.quota(session, org_id, product)
        if q["limit"] is not None and q["used"] >= q["limit"]:
            raise ProblemError(
                402,
                "quota_exceeded",
                "the monthly sandbox time of this organization is used up",
                unit=UNIT,
                limit=q["limit"],
                used=q["used"],
            )

    # ---- lifecycle -------------------------------------------------------------------------------

    async def create(
        self,
        owner: Owner,
        *,
        image: str | None = None,
        ttl_seconds: int | None = None,
        env: dict[str, str] | None = None,
        limits: dict[str, Any] | None = None,
        egress: list[str] | None = None,
    ) -> Sandbox:
        provider = self._provider()
        hosts = self.check_egress(egress)
        s = self.settings
        ttl = s.sandbox_ttl_seconds if ttl_seconds is None else int(ttl_seconds)
        if not 10 <= ttl <= s.sandbox_ttl_seconds:
            raise invalid(
                f"ttl_seconds must be between 10 and {s.sandbox_ttl_seconds}", field="ttl_seconds"
            )
        env = {str(k): str(v) for k, v in (env or {}).items()}
        if len(env) > MAX_ENV or any(not k or "=" in k or "\x00" in k + v for k, v in env.items()):
            raise invalid("env takes up to 50 plain NAME=value pairs", field="env")
        chosen = self.image(image)
        bounds = self.limits(limits)
        now = datetime.now(UTC)
        async with self.sessionmaker() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"sandbox:{owner.org_id}"}
            )
            live = await session.scalar(
                select(func.count())
                .select_from(Sandbox)
                .where(Sandbox.org_id == owner.org_id, Sandbox.status.in_(LIVE))
            )
            if int(live or 0) >= s.sandbox_max_per_org:
                raise ProblemError(
                    429,
                    "sandbox_limit",
                    "this organization already has as many live sandboxes as it may",
                    limit=s.sandbox_max_per_org,
                )
            await self._check_quota(session, owner.org_id, owner.product)
            row = Sandbox(
                id=new_id("sbx"),
                org_id=owner.org_id,
                product=owner.product,
                provider=provider.name,
                image=chosen,
                status=STARTING,
                created_by=owner.created_by[:80],
                run_id=owner.run_id,
                limits={
                    **bounds.public(),
                    "ttl_seconds": ttl,
                    "network": bool(hosts),
                    "egress": hosts,
                },
                exec_count=0,
                seconds_used=0.0,
                expires_at=now + timedelta(seconds=ttl),
                created_at=now,
            )
            session.add(row)
        spec = Spec(
            sandbox_id=row.id,
            org_id=owner.org_id,
            image=chosen,
            ttl_seconds=ttl,
            limits=bounds,
            env=env,
            egress=tuple(hosts),
        )
        try:
            ref = await provider.create(spec)
        except SandboxError as exc:
            await self._finish(row.id, "failed", actor=owner.actor)
            raise _unavailable(exc) from exc
        async with self.sessionmaker() as session, session.begin():
            started = (
                await session.execute(
                    update(Sandbox)
                    .where(Sandbox.id == row.id, Sandbox.status == STARTING)
                    .values(status=RUNNING, provider_ref=ref)
                    .returning(Sandbox)
                )
            ).scalar_one_or_none()
            if started is not None:
                await audit.record(
                    session,
                    org_id=owner.org_id,
                    product=owner.product,
                    actor=owner.actor,
                    action="sandbox.created",
                    subject=row.id,
                    meta={
                        "image": chosen,
                        "provider": provider.name,
                        "run_id": owner.run_id,
                        "egress": hosts,
                    },
                )
        if started is None:  # the reaper gave up on it meanwhile
            await self._destroy(ref)
            raise ProblemError(503, "sandbox_unavailable", "the sandbox took too long to start")
        return started

    async def get(self, session: AsyncSession, sandbox_id: str, org_id: str) -> Sandbox:
        row = await session.get(Sandbox, sandbox_id)
        if row is None or row.org_id != org_id:
            raise not_found("sandbox")
        return row

    async def _live(self, sandbox_id: str, org_id: str, *, quota: bool) -> Sandbox:
        async with self.sessionmaker() as session, session.begin():
            row = await self.get(session, sandbox_id, org_id)
            if row.status not in LIVE:
                raise ProblemError(410, "sandbox_gone", f"the sandbox is {row.status}")
            if row.status != RUNNING or not row.provider_ref:
                raise ProblemError(409, "sandbox_starting", "the sandbox is still starting")
            if row.expires_at <= datetime.now(UTC) + timedelta(seconds=1):
                raise ProblemError(410, "sandbox_gone", "the sandbox's time is over")
            if quota:
                await self._check_quota(session, row.org_id, row.product)
            return row

    async def exec(
        self,
        sandbox_id: str,
        org_id: str,
        argv: list[str],
        *,
        actor: dict[str, Any],
        seconds: int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> ExecResult:
        provider = self._provider()
        s = self.settings
        row = await self._live(sandbox_id, org_id, quota=True)
        remaining = (row.expires_at - datetime.now(UTC)).total_seconds()
        limit = min(s.sandbox_exec_timeout_seconds, int(seconds or s.sandbox_exec_timeout_seconds))
        limit = max(1, min(limit, int(remaining) - 1))
        folder = WORKSPACE if not cwd else workspace_path(cwd)
        ref = str(row.provider_ref)
        try:
            result = await provider.exec(
                ref,
                argv,
                seconds=limit,
                max_output=s.sandbox_max_output_bytes,
                cwd=folder,
                env={str(k): str(v) for k, v in (env or {}).items()},
            )
        except SandboxGoneError as exc:
            SANDBOX_EXECS.labels(provider.name, "gone").inc()
            await self._finish(row.id, "expired", actor=actor)
            raise ProblemError(410, "sandbox_gone", "the sandbox is no longer running") from exc
        except SandboxFileError as exc:
            raise invalid(str(exc)) from exc
        except SandboxError as exc:
            SANDBOX_EXECS.labels(provider.name, "error").inc()
            raise _unavailable(exc) from exc
        outcome = "timeout" if result.timed_out else ("ok" if result.exit_code == 0 else "failed")
        SANDBOX_EXECS.labels(provider.name, outcome).inc()
        async with self.sessionmaker() as session, session.begin():
            await session.execute(
                update(Sandbox)
                .where(Sandbox.id == row.id)
                .values(
                    exec_count=Sandbox.exec_count + 1,
                    seconds_used=Sandbox.seconds_used + result.duration,
                )
            )
            await audit.record(
                session,
                org_id=row.org_id,
                product=row.product,
                actor=actor,
                action="sandbox.exec",
                subject=row.id,
                meta={
                    "program": argv[0][:80],
                    "exit_code": result.exit_code,
                    "duration_ms": round(result.duration * 1000),
                    "timed_out": result.timed_out,
                },
            )
        if result.sandbox_killed:
            await self._finish(row.id, "killed", actor=actor)
        return result

    async def write(
        self, sandbox_id: str, org_id: str, files: list[FileIn], *, actor: dict[str, Any]
    ) -> list[dict[str, Any]]:
        provider = self._provider()
        row = await self._live(sandbox_id, org_id, quota=False)
        prepared = self._files(files)
        try:
            for path, data in prepared:
                await provider.write_file(str(row.provider_ref), path, data)
        except SandboxGoneError as exc:
            await self._finish(row.id, "expired", actor=actor)
            raise ProblemError(410, "sandbox_gone", "the sandbox is no longer running") from exc
        except SandboxFileError as exc:
            raise invalid(str(exc)) from exc
        except SandboxError as exc:
            raise _unavailable(exc) from exc
        return [{"path": path, "size": len(data)} for path, data in prepared]

    def _files(self, files: list[FileIn]) -> list[tuple[str, bytes]]:
        cap = self.settings.sandbox_max_file_bytes
        out: list[tuple[str, bytes]] = []
        for item in files:
            try:
                path = workspace_path(item.path)
            except SandboxFileError as exc:
                raise invalid(str(exc), field="path") from exc
            if len(item.data) > cap:
                raise invalid(f"{item.path} is larger than {cap} bytes", field="content")
            out.append((path, item.data))
        if sum(len(d) for _, d in out) > cap * 4:
            raise invalid("the files are too large together", field="files")
        return out

    async def read(self, sandbox_id: str, org_id: str, path: str) -> tuple[str, bytes]:
        provider = self._provider()
        try:
            full = workspace_path(path)
        except SandboxFileError as exc:
            raise invalid(str(exc), field="path") from exc
        row = await self._live(sandbox_id, org_id, quota=False)
        try:
            data = await provider.read_file(
                str(row.provider_ref), full, self.settings.sandbox_max_file_bytes
            )
        except SandboxGoneError as exc:
            await self._finish(row.id, "expired", actor={"type": "system", "id": "sandbox"})
            raise ProblemError(410, "sandbox_gone", "the sandbox is no longer running") from exc
        except SandboxFileError as exc:
            raise ProblemError(404, "not_found", str(exc), path=path) from exc
        except SandboxError as exc:
            raise _unavailable(exc) from exc
        return full, data

    async def stop(self, sandbox_id: str, org_id: str, *, actor: dict[str, Any]) -> Sandbox:
        async with self.sessionmaker() as session:
            row = await self.get(session, sandbox_id, org_id)
        if row.status in LIVE:
            if row.provider_ref:
                try:
                    await self._provider().destroy(row.provider_ref)
                except SandboxError as exc:
                    raise _unavailable(exc) from exc
            await self._finish(row.id, "stopped", actor=actor)
        async with self.sessionmaker() as session:
            return await self.get(session, sandbox_id, org_id)

    async def run(
        self,
        owner: Owner,
        *,
        argv: list[str],
        files: list[FileIn] | None = None,
        outputs: list[str] | None = None,
        seconds: int | None = None,
        env: dict[str, str] | None = None,
        image: str | None = None,
        egress: list[str] | None = None,
    ) -> dict[str, Any]:
        """A one-shot sandbox: write the files, run one command, read the outputs, stop."""
        self._files(files or [])  # refuse bad input before a sandbox is made
        hosts = self.check_egress(egress)
        lifetime = min(
            self.settings.sandbox_ttl_seconds,
            max(30, int(seconds or self.settings.sandbox_exec_timeout_seconds) + 30),
        )
        row = await self.create(owner, image=image, ttl_seconds=lifetime, env=env, egress=hosts)
        try:
            if files:
                await self.write(row.id, owner.org_id, files, actor=owner.actor)
            result = await self.exec(row.id, owner.org_id, argv, actor=owner.actor, seconds=seconds)
            collected: list[dict[str, Any]] = []
            if not result.sandbox_killed:
                for path in (outputs or [])[:20]:
                    try:
                        full, data = await self.read(row.id, owner.org_id, path)
                        collected.append(file_view(full, data))
                    except ProblemError as exc:
                        collected.append({"path": path, "error": exc.detail})
        finally:
            try:
                await self.stop(row.id, owner.org_id, actor=owner.actor)
            except ProblemError as exc:
                log.warning("sandbox.stop_failed", sandbox=row.id, error=exc.detail)
        return {"sandbox_id": row.id, **result.public(), "outputs": collected}

    async def run_code(
        self,
        owner: Owner,
        *,
        language: str,
        code: str,
        files: list[FileIn] | None = None,
        outputs: list[str] | None = None,
        seconds: int | None = None,
        egress: list[str] | None = None,
    ) -> dict[str, Any]:
        runner = RUNNERS.get(language)
        if runner is None:
            raise invalid(f"language must be one of {', '.join(RUNNERS)}", field="language")
        name, argv = runner
        return await self.run(
            owner,
            argv=argv,
            files=[*(files or []), FileIn(name, code.encode())],
            outputs=outputs,
            seconds=seconds,
            egress=egress,
        )

    # ---- ending ----------------------------------------------------------------------------------

    async def _destroy(self, ref: str) -> bool:
        try:
            await self._provider().destroy(ref)
        except SandboxError as exc:
            log.warning("sandbox.destroy_failed", ref=ref[:16], error=str(exc)[:200])
            return False
        return True

    async def _finish(self, sandbox_id: str, status: str, *, actor: dict[str, Any]) -> None:
        """Close a live row once, meter its lifetime and audit it."""
        now = datetime.now(UTC)
        async with self.sessionmaker() as session, session.begin():
            row = (
                await session.execute(
                    update(Sandbox)
                    .where(Sandbox.id == sandbox_id, Sandbox.status.in_(LIVE))
                    .values(status=status, stopped_at=now)
                    .returning(Sandbox)
                )
            ).scalar_one_or_none()
            if row is None:
                return
            seconds = max(1, math.ceil((now - row.created_at).total_seconds()))
            if status == "failed":
                seconds = 0
            if seconds:
                await billing.record_usage(
                    session,
                    org_id=row.org_id,
                    product=row.product,
                    unit=UNIT,
                    quantity=seconds,
                    key=f"sandbox:{row.id}",
                )
                SANDBOX_SECONDS.labels(row.provider).inc(seconds)
            await audit.record(
                session,
                org_id=row.org_id,
                product=row.product,
                actor=actor,
                action=f"sandbox.{status}",
                subject=row.id,
                meta={"seconds": seconds, "exec_count": row.exec_count},
            )

    async def reap(self) -> int:
        """End sandboxes whose time is over and rows that never finished starting."""
        now = datetime.now(UTC)
        async with self.sessionmaker() as session:
            rows = (
                await session.scalars(
                    select(Sandbox)
                    .where(
                        Sandbox.status.in_(LIVE),
                        (Sandbox.expires_at < now)
                        | ((Sandbox.status == STARTING) & (Sandbox.created_at < now - START_GRACE)),
                    )
                    .order_by(Sandbox.expires_at)
                    .limit(100)
                )
            ).all()
            counts = dict(
                (
                    await session.execute(
                        select(Sandbox.provider, func.count())
                        .where(Sandbox.status.in_(LIVE))
                        .group_by(Sandbox.provider)
                    )
                ).all()
            )
        reaper = {"type": "system", "id": "sandbox-reaper"}
        for row in rows:
            if row.provider_ref and self.provider is not None:
                await self._destroy(row.provider_ref)  # the provider ends it by itself anyway
            await self._finish(
                row.id, "expired" if row.status == RUNNING else "failed", actor=reaper
            )
        if self.provider is not None:
            SANDBOX_LIVE.labels(self.provider.name).set(
                max(0, int(counts.get(self.provider.name, 0)) - len(rows))
            )
        if rows:
            log.info("sandbox.reaped", count=len(rows))
        return len(rows)

    async def close(self) -> None:
        if self.provider is not None:
            await self.provider.close()
