"""On 1 Bahman remind operations to publish next year's holidays before the end of Bahman (daily)."""

from sqlalchemy import select

from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.jobs._common import is_jalali_day, tehran_now
from vaght_api.models.ops import HolidaySet
from vaght_api.services.events import audit
from vaght_common.jalali import to_jalali


async def job(ctx: JobContext) -> int:
    if not is_jalali_day(11, 1):
        return 0
    year = to_jalali(tehran_now().date()).year + 1
    async with system_session(ctx.sessionmaker) as session:
        have = await session.scalar(
            select(HolidaySet.id).where(HolidaySet.year == year, HolidaySet.status == "published")
        )
        if have:
            return 0
        audit(
            session,
            None,
            tenant_id=None,
            action="holiday_set.due",
            target=f"IR:{year}",
            details={"year": year, "by": "end of Bahman"},
        )
    return 1


if __name__ == "__main__":
    run_job("holiday_due", job)
