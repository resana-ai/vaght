"""The ``agents`` role (``resana-core agents``): workers that drive Core-executed agent runs.

:class:`resana_core.agents.runtime.AgentWorker` claims runnable runs (``FOR UPDATE SKIP LOCKED``)
and holds each under a lease, so any number of these processes can run side by side; KEDA scales
them on runnable runs. Timed upkeep (overdue approvals, the model catalog) runs in the scheduler
role (:mod:`resana_core.workers.scheduler`), which has one leader at a time.

``CORE_AGENTS_EMBEDDED=true`` runs a worker inside the API process, for development.
"""

import asyncio
import contextlib
from typing import Any

import structlog
import uvicorn

from resana_core.agents import approvals
from resana_core.agents.runtime import AgentWorker
from resana_core.kit.bus import install_signal_handlers
from resana_core.runtime import Runtime
from resana_core.workers.runner import health

log = structlog.get_logger(__name__)


async def expire_approvals(rt: Runtime) -> int:
    """The scheduler's job: approvals past their deadline expire and their runs go on."""
    async with rt.sessionmaker() as session, session.begin():
        expired = await approvals.expire_due(session, rt.settings)
    if expired:
        log.info("agents.approvals_expired", count=expired)
    return 0


async def _drive(rt: Runtime, stop: asyncio.Event, worker: AgentWorker) -> None:
    task = asyncio.create_task(worker.run(stop))
    try:
        await stop.wait()
    finally:
        stop.set()
        # the worker lets its runs finish the step they are in, then gives them back
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                asyncio.shield(task), timeout=rt.settings.agents_shutdown_seconds + 5
            )
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def embedded(rt: Runtime, stop: asyncio.Event) -> None:
    """A worker inside another process (the API in development); the caller owns the runtime."""
    await _drive(rt, stop, AgentWorker(rt))


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        return None


async def run(rt: Runtime, *, port: int, concurrency: int | None = None) -> None:
    """The ``resana-core agents`` process; ``port`` serves /livez, /readyz and /metrics."""
    stop = asyncio.Event()
    install_signal_handlers(stop.set)
    state: dict[str, Any] = {"ready": False, "info": {}}
    server = _Server(uvicorn.Config(health(state), host="0.0.0.0", port=port, log_level="warning"))
    server_task = asyncio.create_task(server.serve())
    try:
        await rt.start()
        worker = AgentWorker(rt, concurrency=concurrency)
        state["ready"] = True
        state["info"] = {"worker": worker.id, "concurrency": worker.concurrency}
        await _drive(rt, stop, worker)
    finally:
        state["ready"] = False
        await rt.stop()
        server.should_exit = True
        await server_task
