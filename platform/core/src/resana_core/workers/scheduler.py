"""The scheduler role: timed jobs, run by one replica at a time.

Every replica holds a Postgres connection and tries a session advisory lock. The holder is the
leader and runs the jobs; the others are standbys that try again every
``CORE_SCHEDULER_STANDBY_SECONDS`` and take over once the leader's connection ends (a rollout, a
crash or a partition: Postgres releases the lock with the session). The leader checks its
connection on the same interval and stops its jobs as soon as the lock may be gone, so two
leaders never send the same outreach step under one daily cap.
"""

import asyncio
import contextlib
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import structlog
import uvicorn
from prometheus_client import Counter, Gauge
from sqlalchemy import delete, func, select

from resana_core.agents.worker import expire_approvals
from resana_core.kit.bus import install_signal_handlers
from resana_core.models import (
    AgentRun,
    AuthCode,
    BrowserSession,
    Enrollment,
    IdempotencyRecord,
    Message,
    MessengerUpdate,
    OneTimeCode,
    OutboxEvent,
    StoredFile,
    WebhookDelivery,
)
from resana_core.runtime import Runtime
from resana_core.services import bot_updates, erasure, files, network, outreach
from resana_core.workers.runner import health, repeat

log = structlog.get_logger(__name__)

LEADER_LOCK = int.from_bytes(
    hashlib.sha256(b"resana-core:scheduler").digest()[:8], "big", signed=True
)

APPLICATION_NAME = "resana-core-scheduler"  # shows the lock holder in pg_stat_activity

LEADER = Gauge("core_scheduler_leader", "1 while this replica leads the scheduler")
JOB_RUNS = Counter("core_scheduler_job_runs_total", "Scheduler job runs", ["task", "outcome"])
BACKLOG = Gauge("core_backlog", "Work waiting for the worker, measured by the scheduler", ["queue"])


@dataclass(frozen=True)
class Job:
    name: str
    every: float
    run: Callable[[Runtime], Awaitable[int]]


async def cleanup(rt: Runtime) -> int:
    """Delete expired codes, sessions and idempotency records, published outbox rows past
    ``CORE_OUTBOX_RETENTION_DAYS`` (the event bus keeps its own copy for consumers), and bot
    updates delivered or dead-lettered more than ``CORE_MESSENGER_UPDATE_RETENTION_DAYS`` ago."""
    now = datetime.now(UTC)
    removed = 0
    async with rt.sessionmaker() as session, session.begin():
        for statement in (
            delete(OneTimeCode).where(OneTimeCode.expires_at < now - timedelta(days=1)),
            delete(AuthCode).where(AuthCode.expires_at < now - timedelta(hours=1)),
            delete(BrowserSession).where(BrowserSession.expires_at < now - timedelta(days=7)),
            delete(IdempotencyRecord).where(IdempotencyRecord.created_at < now - timedelta(days=2)),
            delete(OutboxEvent).where(
                OutboxEvent.published_at < now - timedelta(days=rt.settings.outbox_retention_days)
            ),
            delete(MessengerUpdate).where(
                MessengerUpdate.status.in_(("delivered", "dead")),
                MessengerUpdate.created_at
                < now - timedelta(days=rt.settings.messenger_update_retention_days),
            ),
        ):
            result = await session.execute(statement)
            removed += int(getattr(result, "rowcount", 0) or 0)
    if removed:
        log.info("core.cleanup", removed=removed)
    return 0  # one pass per interval, however much it removed


async def reap_sandboxes(rt: Runtime) -> int:
    """Close sandboxes whose time is over (their provider has ended them) and meter them."""
    if rt.settings.sandbox_provider == "disabled":
        return 0
    await rt.ai.sandboxes.reap()
    return 0


async def expire_contact_requests(rt: Runtime) -> int:
    async with rt.sessionmaker() as session, session.begin():
        await network.expire_requests(session)
    return 0


async def measure_backlog(rt: Runtime) -> int:
    """Export what is waiting, for alerts and for scaling workers (core_backlog{queue})."""
    now = datetime.now(UTC)
    queries = {
        "outbox": select(func.count()).where(OutboxEvent.published_at.is_(None)),
        "messages": select(func.count()).where(
            Message.status.in_(("queued", "retrying")), Message.next_attempt_at <= now
        ),
        "webhooks": select(func.count()).where(
            WebhookDelivery.status.in_(("pending", "retrying")),
            WebhookDelivery.next_attempt_at <= now,
        ),
        "messenger": select(func.count()).where(
            MessengerUpdate.status.in_(("pending", "retrying")),
            MessengerUpdate.next_attempt_at <= now,
        ),
        "scans": select(func.count()).where(
            StoredFile.scan_status == "queued", StoredFile.deleted_at.is_(None)
        ),
        "outreach": select(func.count()).where(
            Enrollment.status == "active", Enrollment.due_at <= now
        ),
        # Runs the agents role drives: waiting for a worker or under one's lease.
        "agent_runs": select(func.count()).where(
            AgentRun.executor == "core", AgentRun.status.in_(("queued", "running"))
        ),
    }
    async with rt.sessionmaker() as session:
        for queue, query in queries.items():
            BACKLOG.labels(queue).set(int(await session.scalar(query) or 0))
    return 0


def jobs(rt: Runtime) -> list[Job]:
    s = rt.settings
    return [
        Job("outreach", s.scheduler_outreach_seconds, outreach.tick),
        Job("contact_requests", s.scheduler_contact_requests_seconds, expire_contact_requests),
        Job("cleanup", s.scheduler_cleanup_seconds, cleanup),
        Job("backlog", s.scheduler_backlog_seconds, measure_backlog),
        Job("approvals", s.agents_sweep_seconds, expire_approvals),
        Job("sandboxes", s.sandbox_reap_seconds, reap_sandboxes),
        Job("erasure", s.scheduler_erasure_seconds, erasure.erase_due),
        Job("retention", s.scheduler_retention_seconds, files.purge_expired),
        # one leader, so one getUpdates per bot (two pollers make Telegram answer 409)
        Job("messenger_poll", s.messenger_poll_seconds, bot_updates.poll),
    ]


def _counted(job: Job, rt: Runtime) -> Callable[[], Awaitable[int]]:
    async def run() -> int:
        try:
            done = await job.run(rt)
        except Exception:
            JOB_RUNS.labels(job.name, "error").inc()
            raise
        JOB_RUNS.labels(job.name, "ok").inc()
        return done

    return run


async def _lead(rt: Runtime, connection: Any, stop: asyncio.Event) -> None:
    """Run every job until ``stop`` or until the lock's connection fails."""
    lost = asyncio.Event()
    tasks = [
        asyncio.create_task(repeat(job.name, _counted(job, rt), lost, None, job.every))
        for job in jobs(rt)
    ]
    if rt.settings.ai_catalog_refresh_hours > 0:
        tasks.append(asyncio.create_task(rt.ai.catalog_loop(lost)))
    try:
        while not stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=rt.settings.scheduler_standby_seconds)
            if stop.is_set():
                break
            try:
                await asyncio.wait_for(
                    connection.fetchval("SELECT 1"), timeout=rt.settings.scheduler_standby_seconds
                )
            except OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError:
                log.warning("core.scheduler_lock_lost")
                break
    finally:
        lost.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def elect(rt: Runtime, stop: asyncio.Event, state: dict[str, Any]) -> None:
    """Lead while holding the lock, stand by otherwise, until ``stop``."""
    dsn = rt.settings.session_dsn
    wait = rt.settings.scheduler_standby_seconds
    while not stop.is_set():
        connection: Any = None
        try:
            connection = await asyncpg.connect(
                dsn, server_settings={"application_name": APPLICATION_NAME}
            )
            leading = await connection.fetchval("SELECT pg_try_advisory_lock($1)", LEADER_LOCK)
        except OSError, asyncpg.PostgresError, asyncpg.InterfaceError:
            log.warning("core.scheduler_db_unavailable")
            leading = False
        try:
            state["info"] = {"role": "leader" if leading else "standby"}
            state["ready"] = connection is not None
            if leading:
                LEADER.set(1)
                log.info("core.scheduler_leading")
                await _lead(rt, connection, stop)
                log.info("core.scheduler_stepped_down")
        finally:
            LEADER.set(0)
            state["info"] = {"role": "standby"}
            if connection is not None:
                with contextlib.suppress(Exception):
                    await connection.close()
        if not stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=wait)


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        return None


async def run(rt: Runtime, *, port: int | None, stop: asyncio.Event | None = None) -> None:
    """The ``resana-core scheduler`` process; ``port`` serves /livez, /readyz and /metrics.

    Without ``stop`` this is the process: it starts and stops the runtime and stops on SIGTERM.
    With ``stop`` (embedded in the API, or a test) the caller owns the runtime.
    """
    own_stop = stop is None
    stop = stop or asyncio.Event()
    if own_stop:
        install_signal_handlers(stop.set)
    state: dict[str, Any] = {"ready": False, "info": {"role": "standby"}}
    server = None
    server_task = None
    if port is not None:
        server = _Server(
            uvicorn.Config(health(state), host="0.0.0.0", port=port, log_level="warning")
        )
        server_task = asyncio.create_task(server.serve())
    try:
        if own_stop:
            await rt.start()
        await elect(rt, stop, state)
    finally:
        state["ready"] = False
        if own_stop:
            await rt.stop()
        if server is not None and server_task is not None:
            server.should_exit = True
            await server_task
