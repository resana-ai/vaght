"""Expire one-time links past their deadline: free holds, publish vaght.scheduling_link.expired (every 5 minutes)."""

from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.services import links


async def job(ctx: JobContext) -> int:
    async with system_session(ctx.sessionmaker) as session:
        return await links.expire_due(session)


if __name__ == "__main__":
    run_job("links", job)
