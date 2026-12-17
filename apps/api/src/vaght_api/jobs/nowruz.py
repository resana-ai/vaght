"""On 1 Esfand suggest closing 1-13 Farvardin and warn hosts with open hours in the holidays (daily)."""

from datetime import timedelta

from sqlalchemy import select

from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.jobs._common import is_jalali_day, tehran_now
from vaght_api.models.hosting import Host, Schedule
from vaght_api.services.calendars import open_notice
from vaght_common.jalali import to_gregorian, to_jalali


async def job(ctx: JobContext) -> int:
    if not is_jalali_day(12, 1):
        return 0
    year = to_jalali(tehran_now().date()).year + 1
    first, last = to_gregorian(year, 1, 1), to_gregorian(year, 1, 13)
    handled = 0
    async with system_session(ctx.sessionmaker) as session:
        for schedule in (
            await session.scalars(
                select(Schedule).where(Schedule.is_default.is_(True), Schedule.region.is_not(None))
            )
        ).all():
            host = await session.get(Host, schedule.host_id)
            if host is None:
                continue
            await open_notice(
                session,
                host.tenant_id,
                host.id,
                "nowruz",
                f"nowruz-{year}",
                {"from": first.isoformat(), "to": last.isoformat(), "jalali_year": year},
                "info",
            )
            handled += 1
    _ = timedelta
    return handled


if __name__ == "__main__":
    run_job("nowruz", job)
