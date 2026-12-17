"""Recompute the round-robin fairness counters over 30 days (nightly 03:00)."""

from sqlalchemy import select

from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.booking import Pool
from vaght_api.services import pools


async def job(ctx: JobContext) -> int:
    async with system_session(ctx.sessionmaker) as session:
        total = 0
        for pool in (await session.scalars(select(Pool))).all():
            total += await pools.recompute(session, pool)
        return total


if __name__ == "__main__":
    run_job("fairness", job)
