"""Send each host their daily digest at the hour they chose (every minute)."""

from datetime import timedelta

from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.domain.tz import local_day_bounds, zone
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.booking import Booking, EventType
from vaght_api.models.hosting import Host, HostSettings, Notice


async def job(ctx: JobContext) -> int:
    now = clock.now()
    sent = 0
    async with system_session(ctx.sessionmaker) as session:
        rows = (
            await session.execute(
                select(HostSettings, Host)
                .join(Host, Host.id == HostSettings.host_id)
                .where(HostSettings.daily_digest_at.is_not(None))
            )
        ).all()
        for settings, host in rows:
            local = now.astimezone(zone(host.time_zone))
            if local.strftime("%H:%M") != settings.daily_digest_at:
                continue
            day = local_day_bounds(local.date(), zone(host.time_zone))
            todays = (
                await session.scalars(
                    select(Booking).where(
                        Booking.host_ids.contains([host.id]),
                        Booking.status == "confirmed",
                        Booking.start_at >= day.start,
                        Booking.start_at < day.end,
                    )
                )
            ).all()
            alerts = (
                await session.scalars(
                    select(Notice).where(Notice.host_id == host.id, Notice.resolved_at.is_(None))
                )
            ).all()
            await ctx.platform.notify_user(
                user_id=host.user_id,
                org_id=host.tenant_id,
                kind="vaght.digest",
                title={"fa": "خلاصه‌ی امروز", "en": "Your day"},
                body={
                    "fa": f"{len(todays)} جلسه امروز، {len(alerts)} هشدار باز",
                    "en": f"{len(todays)} meetings today, {len(alerts)} open alerts",
                },
                link=f"{str(ctx.settings.web_url).rstrip(chr(47))}/app",
            )
            sent += 1
    _ = (timedelta, EventType)
    return sent


if __name__ == "__main__":
    run_job("digest", job)
