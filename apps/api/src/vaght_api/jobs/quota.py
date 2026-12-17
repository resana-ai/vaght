"""Warn at 80% and 100% of the monthly SMS allowance and prefer Bale/e-mail after it (every 15 minutes)."""

from sqlalchemy import func, select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.booking import Reminder
from vaght_api.models.hosting import Host
from vaght_api.services import plans
from vaght_api.services.calendars import open_notice


async def job(ctx: JobContext) -> int:
    now = clock.now()
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    handled = 0
    async with system_session(ctx.sessionmaker) as session:
        rows = (
            await session.execute(
                select(Reminder.tenant_id, func.count())
                .where(
                    Reminder.channel == "sms",
                    Reminder.status.in_(("sent", "fell_back")),
                    Reminder.sent_at >= month,
                )
                .group_by(Reminder.tenant_id)
            )
        ).all()
        for tenant_id, used in rows:
            ent = await plans.entitlements(ctx.platform, tenant_id)
            limit = plans.limit_of(ent, "sms_monthly")
            if limit <= 0:
                continue
            percent = 100 if used >= limit else 80 if used >= 0.8 * limit else 0
            host = await session.scalar(
                select(Host).where(Host.tenant_id == tenant_id).order_by(Host.created_at)
            )
            if percent and host is not None:
                await open_notice(
                    session,
                    tenant_id,
                    host.id,
                    "sms_quota",
                    f"{month:%Y-%m}:{percent}",
                    {"percent": percent, "used": used, "limit": limit},
                    "warning",
                )
                handled += 1
    return handled


if __name__ == "__main__":
    run_job("quota", job)
