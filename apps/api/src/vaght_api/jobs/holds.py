"""Expire holds and warn the coordinator two hours before a hold ends (every minute)."""

from datetime import timedelta

from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.booking import Hold, SchedulingLink
from vaght_api.services import links
from vaght_api.services.calendars import open_notice


async def job(ctx: JobContext) -> int:
    now = clock.now()
    async with system_session(ctx.sessionmaker) as session:
        expired = await links.expire_holds(session, now)
        soon = (
            await session.scalars(
                select(Hold).where(
                    Hold.status == "active",
                    Hold.notified_expiring.is_(False),
                    Hold.expires_at <= now + timedelta(hours=2),
                    Hold.expires_at > now,
                )
            )
        ).all()
        for hold in soon:
            link = (
                await session.get(SchedulingLink, hold.scheduling_link_id)
                if hold.scheduling_link_id
                else None
            )
            hold.notified_expiring = True
            await open_notice(
                session,
                hold.tenant_id,
                hold.host_ids[0],
                "hold_expiring",
                hold.id,
                {"hold_id": hold.id, "link_id": link.id if link else None},
                "info",
            )
        return expired + len(soon)


if __name__ == "__main__":
    run_job("holds", job)
