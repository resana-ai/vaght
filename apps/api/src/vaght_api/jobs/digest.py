"""Send each host their daily digest at the hour they chose (every minute)."""

from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.domain.tz import local_day_bounds, zone
from vaght_api.errors import Problem
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.booking import Booking
from vaght_api.models.hosting import Host, HostSettings, Notice


async def job(ctx: JobContext) -> int:
    now = clock.now()
    sent = 0
    failed: Problem | None = None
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
            # Both schedulers and a retry of a scheduled job must reach the same
            # delivery, even when a local hour repeats at the end of DST.
            key = uuid5(NAMESPACE_URL, f"vaght:digest:{host.tenant_id}:{host.id}:{local.date()}")
            count = len(todays)
            open_alerts = len(alerts)
            try:
                await ctx.platform.notify_user(
                    user_id=host.user_id,
                    org_id=host.tenant_id,
                    kind="vaght.digest",
                    title={"fa": "خلاصه‌ی امروز", "en": "Your day"},
                    body={
                        "fa": f"{count} جلسه امروز، {open_alerts} هشدار باز",
                        "en": f"{count} {'meeting' if count == 1 else 'meetings'} today, "
                        f"{open_alerts} open {'alert' if open_alerts == 1 else 'alerts'}",
                    },
                    link=f"{str(ctx.settings.web_url).rstrip(chr(47))}/app",
                    idempotency_key=key.hex,
                )
                sent += 1
            except Problem as error:
                # A conflict or rejected recipient must not suppress unrelated digests.
                failed = error
    if failed is not None:
        raise failed
    return sent


if __name__ == "__main__":
    run_job("digest", job)
