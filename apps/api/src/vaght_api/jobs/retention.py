"""Anonymise guest data after the retention period; purge old logs (daily 04:00)."""

from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.services import privacy


async def job(ctx: JobContext) -> int:
    async with system_session(ctx.sessionmaker) as session:
        counts = await privacy.retention_run(session)
    return sum(counts.values())


if __name__ == "__main__":
    run_job("retention", job)
