"""Deliver due reminders and confirmations (every minute)."""

from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.services import reminders


async def job(ctx: JobContext) -> int:
    async with system_session(ctx.sessionmaker) as session:
        return await reminders.run_due(session, ctx.platform, ctx.settings)


if __name__ == "__main__":
    run_job("reminders", job)
