"""Plausible dates: values far outside this range break date arithmetic and PostgreSQL ranges."""

from datetime import date, datetime

FIRST_YEAR, LAST_YEAR = 1900, 2100


def plausible(value: date | datetime) -> bool:
    return FIRST_YEAR <= value.year <= LAST_YEAR
