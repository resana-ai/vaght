"""End the 301 redirect after 90 days and free the address after 180 (daily)."""

from sqlalchemy import delete

from vaght_api import clock
from vaght_api.db import rows_affected, system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.hosting import UsernameHistory


async def job(ctx: JobContext) -> int:
    async with system_session(ctx.sessionmaker) as session:
        gone = await session.execute(
            delete(UsernameHistory).where(UsernameHistory.locked_until < clock.now())
        )
        return rows_affected(gone)


if __name__ == "__main__":
    run_job("usernames", job)
