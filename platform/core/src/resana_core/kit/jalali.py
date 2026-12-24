from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

from resana_core.kit.text import to_ascii_digits, to_fa_digits

TEHRAN = ZoneInfo("Asia/Tehran")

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
WEEKDAYS_FA = ("دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه")


def _div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def _mod(a: int, b: int) -> int:
    return a - _div(a, b) * b


@dataclass(frozen=True, slots=True, order=True)
class JDate:
    year: int
    month: int
    day: int

    def __str__(self) -> str:
        return f"{self.year:04d}/{self.month:02d}/{self.day:02d}"

    def to_gregorian(self) -> date:
        return jalali_to_gregorian(self.year, self.month, self.day)

    def format_fa(self, *, with_weekday: bool = False) -> str:
        text = f"{self.day} {MONTHS_FA[self.month - 1]} {self.year}"
        if with_weekday:
            text = f"{WEEKDAYS_FA[self.to_gregorian().weekday()]} {text}"
        return to_fa_digits(text)


def _jal_cal(jy: int, without_leap: bool = False) -> tuple[int, int, int]:
    bl = len(_BREAKS)
    gy = jy + 621
    leap_j = -14
    jp = _BREAKS[0]
    if jy < jp or jy >= _BREAKS[-1]:
        raise ValueError(f"invalid Jalali year {jy}")
    jump = 0
    for i in range(1, bl):
        jm = _BREAKS[i]
        jump = jm - jp
        if jy < jm:
            break
        leap_j = leap_j + _div(jump, 33) * 8 + _div(_mod(jump, 33), 4)
        jp = jm
    n = jy - jp
    leap_j = leap_j + _div(n, 33) * 8 + _div(_mod(n, 33) + 3, 4)
    if _mod(jump, 33) == 4 and jump - n == 4:
        leap_j += 1
    leap_g = _div(gy, 4) - _div((_div(gy, 100) + 1) * 3, 4) - 150
    march = 20 + leap_j - leap_g
    if without_leap:
        return 0, gy, march
    if jump - n < 6:
        n = n - jump + _div(jump + 4, 33) * 33
    leap = _mod(_mod(n + 1, 33) - 1, 4)
    if leap == -1:
        leap = 4
    return leap, gy, march


def _g2d(gy: int, gm: int, gd: int) -> int:
    d = (
        _div((gy + _div(gm - 8, 6) + 100100) * 1461, 4)
        + _div(153 * _mod(gm + 9, 12) + 2, 5)
        + gd
        - 34840408
    )
    return d - _div(_div(gy + 100100 + _div(gm - 8, 6), 100) * 3, 4) + 752


def _d2g(jdn: int) -> tuple[int, int, int]:
    j = 4 * jdn + 139361631
    j = j + _div(_div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908
    i = _div(_mod(j, 1461), 4) * 5 + 308
    gd = _div(_mod(i, 153), 5) + 1
    gm = _mod(_div(i, 153), 12) + 1
    gy = _div(j, 1461) - 100100 + _div(8 - gm, 6)
    return gy, gm, gd


def _j2d(jy: int, jm: int, jd: int) -> int:
    _, gy, march = _jal_cal(jy, without_leap=True)
    return _g2d(gy, 3, march) + (jm - 1) * 31 - _div(jm, 7) * (jm - 7) + jd - 1


def _d2j(jdn: int) -> tuple[int, int, int]:
    gy = _d2g(jdn)[0]
    jy = gy - 621
    leap, _, march = _jal_cal(jy)
    k = jdn - _g2d(gy, 3, march)
    if k >= 0:
        if k <= 185:
            return jy, 1 + _div(k, 31), _mod(k, 31) + 1
        k -= 186
    else:
        jy -= 1
        k += 179
        if leap == 1:
            k += 1
    return jy, 7 + _div(k, 30), _mod(k, 30) + 1


def is_leap(jy: int) -> bool:
    return _jal_cal(jy)[0] == 0


def month_length(jy: int, jm: int) -> int:
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_leap(jy) else 29


def gregorian_to_jalali(value: date) -> JDate:
    return JDate(*_d2j(_g2d(value.year, value.month, value.day)))


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> date:
    if not 1 <= jm <= 12 or not 1 <= jd <= month_length(jy, jm):
        raise ValueError(f"invalid Jalali date {jy}/{jm}/{jd}")
    return date(*_d2g(_j2d(jy, jm, jd)))


def to_jalali(moment: datetime, tz: tzinfo = TEHRAN) -> JDate:
    if moment.tzinfo is None:
        raise ValueError("naive datetime: store and pass UTC-aware datetimes only")
    return gregorian_to_jalali(moment.astimezone(tz).date())


def format_datetime_fa(moment: datetime, tz: tzinfo = TEHRAN) -> str:
    local = moment.astimezone(tz)
    jd = gregorian_to_jalali(local.date())
    return f"{jd.format_fa(with_weekday=True)}، ساعت {to_fa_digits(local.strftime('%H:%M'))}"


def format_datetime_en(moment: datetime, tz: tzinfo = TEHRAN) -> str:
    local = moment.astimezone(tz)
    return f"{local.strftime('%A, %d %B %Y')} at {local.strftime('%H:%M')} (Tehran time)"


def format_datetime(moment: datetime, locale: str = "en", tz: tzinfo = TEHRAN) -> str:
    return format_datetime_en(moment, tz) if locale == "en" else format_datetime_fa(moment, tz)


def parse_jalali(text: str) -> date:
    parts = [p for p in to_ascii_digits(text).replace("-", "/").split("/") if p]
    if len(parts) != 3:
        raise ValueError(f"not a Jalali date: {text!r}")
    return jalali_to_gregorian(int(parts[0]), int(parts[1]), int(parts[2]))


def iran_weekday(value: date) -> int:
    return (value.weekday() + 2) % 7


def add_days(value: date, days: int) -> date:
    return value + timedelta(days=days)
