"""Wake-ups through Postgres LISTEN/NOTIFY: new steps for SSE streams, runnable runs for workers.

One listening connection per process fans notifications out to asyncio events. Callers always
poll as well (``CORE_AGENTS_POLL_SECONDS``), so a lost notification only adds latency.
"""

import asyncio
import contextlib
from collections import defaultdict
from typing import Any

import asyncpg
import structlog

log = structlog.get_logger(__name__)

CHANNELS = ("agent_steps", "agent_runs")


class RunNotifier:
    def __init__(self, database_url: str) -> None:
        self._dsn = database_url.replace("postgresql+asyncpg://", "postgresql://")
        self._waiters: dict[str, set[asyncio.Event]] = defaultdict(set)
        self.runnable = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def _ensure(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._listen())

    async def _listen(self) -> None:
        while not self._stop.is_set():
            try:
                connection = await asyncpg.connect(self._dsn)
            except (OSError, asyncpg.PostgresError) as exc:
                log.warning("agents.listen_unavailable", error=str(exc)[:200])
                await asyncio.sleep(5)
                continue
            try:
                await connection.add_listener("agent_steps", self._on_step)
                await connection.add_listener("agent_runs", self._on_run)
                await self._stop.wait()
            except (OSError, asyncpg.PostgresError) as exc:
                log.warning("agents.listen_lost", error=str(exc)[:200])
            finally:
                with contextlib.suppress(Exception):
                    await connection.close()

    def _on_step(self, *args: Any) -> None:
        payload = str(args[-1])
        run_id = payload.split(":", 1)[0]
        for event in self._waiters.get(run_id, ()):
            event.set()

    def _on_run(self, *args: Any) -> None:
        self.runnable.set()
        run_id = str(args[-1])
        for event in self._waiters.get(run_id, ()):
            event.set()

    def watch(self, run_id: str) -> asyncio.Event:
        self._ensure()
        event = asyncio.Event()
        self._waiters[run_id].add(event)
        return event

    def unwatch(self, run_id: str, event: asyncio.Event) -> None:
        waiters = self._waiters.get(run_id)
        if waiters is not None:
            waiters.discard(event)
            if not waiters:
                self._waiters.pop(run_id, None)

    def listen_for_runs(self) -> asyncio.Event:
        self._ensure()
        return self.runnable

    async def close(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
