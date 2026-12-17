"""Close requests nobody answered, ask the host who came, then complete the booking
(every 5 minutes)."""

from sqlalchemy import select

from vaght_api import clock
from vaght_api.db import system_session
from vaght_api.jobs import JobContext, run_job
from vaght_api.models.booking import Booking
from vaght_api.services import bookings
from vaght_api.services.reminders import queue_message


async def job(ctx: JobContext) -> int:
    now = clock.now()
    handled = 0
    async with system_session(ctx.sessionmaker) as session:
        handled += await bookings.close_unanswered(session, now)
        asking = (
            await session.scalars(
                select(Booking).where(
                    Booking.status == "confirmed",
                    Booking.ask_attendance_at.is_not(None),
                    Booking.ask_attendance_at <= now,
                )
            )
        ).all()
        for booking in asking:
            booking.ask_attendance_at = None
            await queue_message(session, booking, "ask_attendance", "host")
            handled += 1
        finished = (
            await session.scalars(
                select(Booking)
                .where(
                    Booking.status == "confirmed", Booking.end_at <= now - bookings.COMPLETE_AFTER
                )
                .with_for_update(skip_locked=True)
            )
        ).all()
        for booking in finished:
            handled += int(await bookings.complete(session, booking, now))
    return handled


if __name__ == "__main__":
    run_job("attendance", job)
