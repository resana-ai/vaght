"""Scheduled jobs: one module per row of the product doc's "background jobs" table.

Each runs as ``python -m vaght_api.jobs.<name>`` from a Kubernetes CronJob
(``concurrencyPolicy: Forbid``, ``timeZone: Asia/Tehran``) and must be idempotent: a rerun after a
crash changes nothing twice.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import anyio
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.db import SessionMaker, create_sessionmaker, system_session, tenant_session
from vaght_api.platform import Platform
from vaght_api.settings import Settings, get_settings
from vaght_common.logs import configure_logging


@dataclass
class JobContext:
    settings: Settings
    sessionmaker: SessionMaker
    platform: Platform


def run_job(name: str, job: Callable[[JobContext], Awaitable[int]]) -> None:
    """Run a job to completion; logs how many items it handled."""

    async def _main() -> None:
        from vaght_api.main import build_platform

        settings = get_settings()
        configure_logging(settings.log_level)
        log = structlog.get_logger().bind(job=name)
        engine, sessionmaker = create_sessionmaker(str(settings.database_url))
        platform = build_platform(settings)
        try:
            handled = await job(JobContext(settings, sessionmaker, platform))
            log.info("job_finished", handled=handled)
        finally:
            await platform.aclose()
            await engine.dispose()

    anyio.run(_main)


async def each_tenant(
    ctx: JobContext,
    column: Any,
    work: Callable[[AsyncSession, str], Awaitable[int]],
) -> int:
    """Run ``work`` once per organisation that has rows in ``column``'s table, each in its own
    transaction bound to that organisation (a failure in one never blocks the others)."""
    async with system_session(ctx.sessionmaker) as session:
        tenants = sorted(set((await session.scalars(select(column).distinct())).all()))
    handled = 0
    for tenant_id in tenants:
        try:
            async with tenant_session(ctx.sessionmaker, tenant_id) as session:
                handled += await work(session, tenant_id)
        except Exception:  # logged with the tenant; the next organisation still runs
            structlog.get_logger().exception("job_tenant_failed", tenant_id=tenant_id)
    return handled
