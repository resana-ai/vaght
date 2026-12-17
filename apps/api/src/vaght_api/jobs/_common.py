"""Shared pieces of the job entrypoints: one function per job, runnable on its own or in the dev
scheduler. Jobs are idempotent: a rerun after a crash changes nothing twice."""

from datetime import date, datetime

from vaght_api import clock
from vaght_api.domain.tz import TEHRAN
from vaght_common.jalali import to_jalali


def tehran_now() -> datetime:
    return clock.now().astimezone(TEHRAN)


def jalali_today() -> tuple[int, int, int]:
    j = to_jalali(tehran_now().date())
    return j.year, j.month, j.day


def is_jalali_day(month: int, day: int, today: date | None = None) -> bool:
    j = to_jalali(today or tehran_now().date())
    return (j.month, j.day) == (month, day)
