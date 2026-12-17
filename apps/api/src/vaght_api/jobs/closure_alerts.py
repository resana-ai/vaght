"""At 07:00 on a closure day, text hosts who have not acted on affected bookings (daily 07:00 Tehran)."""

from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.hosting import Host, Notice
from vaght_api.models.ops import ClosureProposal, SuddenClosure
from vaght_api.services import messages
from vaght_common.phone import normalize_phone


async def job(ctx: JobContext) -> int:
    today = (
        clock.now().astimezone(__import__("vaght_api.domain.tz", fromlist=["TEHRAN"]).TEHRAN).date()
    )
    sent = 0
    caps = await ctx.platform.capabilities()
    async with system_session(ctx.sessionmaker) as session:
        for closure in (
            await session.scalars(select(SuddenClosure).where(SuddenClosure.status == "published"))
        ).all():
            if today not in closure.dates:
                continue
            for notice in (
                await session.scalars(
                    select(Notice).where(
                        Notice.kind == "closure",
                        Notice.subject_id == closure.id,
                        Notice.resolved_at.is_(None),
                    )
                )
            ).all():
                acted = await session.scalar(
                    select(ClosureProposal.id).where(
                        ClosureProposal.closure_id == closure.id,
                        ClosureProposal.host_id == notice.host_id,
                    )
                )
                host = await session.get(Host, notice.host_id)
                phone = normalize_phone(host.phone) if host and host.phone else None
                if acted or host is None or not phone or not caps.sms or notice.data.get("texted"):
                    continue
                text = messages.render(
                    "host_closure",
                    host.locale,
                    "sms",
                    {"count": notice.data.get("count", 0), "cause_text": closure.cause},
                )
                await ctx.platform.send_message(
                    channel="sms",
                    to=phone,
                    body=text.body,
                    locale=host.locale,
                    org_id=host.tenant_id,
                    idempotency_key=f"closure07:{closure.id}:{host.id}",
                )
                notice.data = {**notice.data, "texted": True}
                sent += 1
    return sent


if __name__ == "__main__":
    run_job("closure_alerts", job)
