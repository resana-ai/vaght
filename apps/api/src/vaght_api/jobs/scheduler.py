"""The development scheduler: runs every job of ``jobs/`` on its schedule in one process
(``python -m vaght_api.jobs.scheduler``). Production runs each as a Kubernetes CronJob instead
(``concurrencyPolicy: Forbid``, ``timeZone: Asia/Tehran``); the jobs are the same code.

Every few seconds the loop looks at what is due; a failure of one job is logged and never stops
the others. Daily jobs fire once at their Tehran time.
"""

import importlib
import signal
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, datetime

import anyio
import structlog
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

from vaght_api.db import create_sessionmaker
from vaght_api.jobs import JobContext
from vaght_api.jobs._common import tehran_now
from vaght_api.main import build_platform
from vaght_api.settings import get_settings
from vaght_common.logs import configure_logging

log = structlog.get_logger()
RUNS = Counter("vaght_job_runs_total", "Scheduled job runs", ["job", "outcome"])

type JobFn = Callable[[JobContext], Awaitable[int]]


@dataclass
class Entry:
    name: str
    every: float | None = None  # seconds
    at: str | None = None  # "HH:MM" Tehran, once a day
    last: float = 0.0
    last_day: date | None = field(default=None)

    def due(self, mono: float, now: datetime) -> bool:
        if self.every is not None:
            return mono - self.last >= self.every
        assert self.at is not None  # noqa: S101
        return now.strftime("%H:%M") >= self.at and self.last_day != now.date()


SCHEDULE = [
    Entry("reminders", every=30),
    Entry("holds", every=60),
    Entry("links", every=300),
    Entry("attendance", every=300),
    Entry("quota", every=900),
    Entry("digest", every=60),
    Entry("fairness", at="03:00"),
    Entry("retention", at="04:00"),
    Entry("usernames", at="04:30"),
    Entry("nowruz", at="06:00"),
    Entry("holiday_due", at="06:05"),
    Entry("closure_alerts", at="07:00"),
]


async def run_once(entry: Entry, ctx: JobContext) -> None:
    module = importlib.import_module(f"vaght_api.jobs.{entry.name}")
    job: JobFn = module.job
    try:
        handled = await job(ctx)
        RUNS.labels(entry.name, "ok").inc()
        if handled:
            log.info("job_finished", job=entry.name, handled=handled)
    except Exception:  # one failing job must not stop the rest
        RUNS.labels(entry.name, "error").inc()
        log.exception("job_failed", job=entry.name)


async def serve_health(port: int) -> None:
    async def handle(stream: anyio.abc.SocketStream) -> None:
        async with stream:
            # A load balancer can close a TCP probe without sending an HTTP request.
            # Keep that connection's lifetime independent of the scheduler task group.
            with (
                anyio.move_on_after(5),
                suppress(
                    anyio.EndOfStream, anyio.BrokenResourceError, anyio.ClosedResourceError, OSError
                ),
            ):
                request = (await stream.receive(4096)).decode(errors="replace")
                path = request.split(" ")[1] if request.count(" ") >= 2 else "/"
                body, kind = (
                    (generate_latest(), CONTENT_TYPE_LATEST)
                    if path.startswith("/metrics")
                    else (b'{"status":"ok"}', "application/json")
                )
                head = f"HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                await stream.send(head.encode() + body)

    listener = await anyio.create_tcp_listener(local_port=port)
    async with listener:
        await listener.serve(handle)


async def main() -> None:  # pragma: no cover - exercised in the local stack
    import os

    settings = get_settings()
    configure_logging(settings.log_level)
    engine, sessionmaker = create_sessionmaker(str(settings.database_url))
    platform = build_platform(settings)
    ctx = JobContext(settings, sessionmaker, platform)
    stop = anyio.Event()
    log.info("scheduler_started", jobs=[e.name for e in SCHEDULE])
    try:
        async with anyio.create_task_group() as tg:

            async def watch_signals() -> None:
                with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                    async for _ in signals:
                        stop.set()
                        return

            tg.start_soon(watch_signals)
            tg.start_soon(serve_health, int(os.environ.get("VAGHT_SCHEDULER_PORT", "8000")))
            while not stop.is_set():
                mono, now = time.monotonic(), tehran_now()
                for entry in SCHEDULE:
                    if entry.due(mono, now):
                        entry.last, entry.last_day = mono, now.date()
                        await run_once(entry, ctx)
                with anyio.move_on_after(2):
                    await stop.wait()
            tg.cancel_scope.cancel()
    finally:
        await platform.aclose()
        await engine.dispose()


if __name__ == "__main__":  # pragma: no cover
    anyio.run(main)
