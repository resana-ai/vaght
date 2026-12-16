"""Jalali calendar for business rules that are defined in Jalali months (payroll cut-offs, reports).

Same algorithm as ``@resana/ui/jalali`` (Borkowski); dates are stored as ISO/UTC and converted only
where a rule or a display needs Jalali.
"""

from dataclasses import dataclass
from datetime import date, timedelta

_BREAKS = (
    -61,
    9,
    38,
    199,
    426,
    686,
    756,
    818,
    1111,
    1181,
    1210,
    1635,
    2060,
    2097,
    2192,
    2262,
    2324,
    2394,
    2456,
    3178,
)

MONTHS_FA = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)
MONTHS_EN = (
    "Farvardin",
    "Ordibehesht",
    "Khordad",
    "Tir",
    "Mordad",
    "Shahrivar",
    "Mehr",
    "Aban",
    "Azar",
    "Dey",
    "Bahman",
    "Esfand",
)


def _div(a: int, b: int) -> int:
    return int(a / b)


def _mod(a: int, b: int) -> int:
    return a - _div(a, b) * b


@dataclass(frozen=True, slots=True)
class JalaliDate:
    year: int
    month: int
    day: int

    def to_gregorian(self) -> date:
        return to_gregorian(self.year, self.month, self.day)

    def format(self, locale: str = "fa") -> str:
        names = MONTHS_FA if locale == "fa" else MONTHS_EN
        return f"{self.day} {names[self.month - 1]} {self.year}"


def _jal_cal(jy: int) -> tuple[int, int, int]:
    gy = jy + 621
    leap_j = -14
    jp = _BREAKS[0]
    if jy < jp or jy >= _BREAKS[-1]:
        raise ValueError(f"Jalali year out of range: {jy}")
    jump = 0
    for jm in _BREAKS[1:]:
        jump = jm - jp
        if jy < jm:
            break
        leap_j += _div(jump, 33) * 8 + _div(_mod(jump, 33), 4)
        jp = jm
    n = jy - jp
    leap_j += _div(n, 33) * 8 + _div(_mod(n, 33) + 3, 4)
    if _mod(jump, 33) == 4 and jump - n == 4:
        leap_j += 1
    leap_g = _div(gy, 4) - _div((_div(gy, 100) + 1) * 3, 4) - 150
    march = 20 + leap_j - leap_g
    if jump - n < 6:
        n = n - jump + _div(jump + 4, 33) * 33
    leap = _mod(_mod(n + 1, 33) - 1, 4)
    if leap == -1:
        leap = 4
    return leap, gy, march


def is_leap(jy: int) -> bool:
    return _jal_cal(jy)[0] == 0


def month_length(jy: int, jm: int) -> int:
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_leap(jy) else 29


def to_gregorian(jy: int, jm: int, jd: int) -> date:
    if not 1 <= jm <= 12 or not 1 <= jd <= month_length(jy, jm):
        raise ValueError(f"Invalid Jalali date {jy}/{jm}/{jd}")
    _, gy, march = _jal_cal(jy)
    nowruz = date(gy, 3, march)
    offset = (jm - 1) * 31 - _div(jm, 7) * (jm - 7) + jd - 1
    return nowruz + timedelta(days=offset)


def to_jalali(value: date) -> JalaliDate:
    jy = value.year - 621
    leap, gy, march = _jal_cal(jy)
    k = (value - date(gy, 3, march)).days
    if k >= 0:
        if k <= 185:
            return JalaliDate(jy, 1 + k // 31, k % 31 + 1)
        k -= 186
        return JalaliDate(jy, 7 + k // 30, k % 30 + 1)
    # before Nowruz: the date belongs to the second half of the previous Jalali year
    k += 179 + (1 if leap == 1 else 0)
    return JalaliDate(jy - 1, 7 + k // 30, k % 30 + 1)


def month_bounds(jy: int, jm: int) -> tuple[date, date]:
    """First and last Gregorian day of a Jalali month (inclusive)."""
    return to_gregorian(jy, jm, 1), to_gregorian(jy, jm, month_length(jy, jm))


def add_months(jy: int, jm: int, delta: int) -> tuple[int, int]:
    index = jy * 12 + (jm - 1) + delta
    return index // 12, index % 12 + 1
