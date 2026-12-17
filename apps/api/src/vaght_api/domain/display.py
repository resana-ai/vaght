"""How a time is shown to a person: Jalali or Gregorian, Persian or Latin digits, zone named.

Stored times are UTC; these helpers only format (spec §1 "چه چیزی برای ایران فرق دارد").
``چهارشنبه ۱۵ مهر ۱۴۰۵، ساعت ۱۰:۳۰ (تهران)`` is the guest's confirmation line.
"""

from datetime import date, datetime
from typing import Literal

from vaght_api.domain.tz import TEHRAN, weekday_index, zone
from vaght_common.jalali import MONTHS_EN, MONTHS_FA, to_jalali
from vaght_common.persian import to_persian_digits

type Calendar = Literal["jalali", "gregorian"]
type Locale = Literal["fa", "en"]

WEEKDAYS_FA = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه")
WEEKDAYS_EN = ("Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
GREGORIAN_FA = (
    "ژانویه",
    "فوریه",
    "مارس",
    "آوریل",
    "مه",
    "ژوئن",
    "ژوئیه",
    "اوت",
    "سپتامبر",
    "اکتبر",
    "نوامبر",
    "دسامبر",
)
GREGORIAN_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
ZONE_NAMES_FA = {
    "Asia/Tehran": "تهران",
    "Europe/Berlin": "برلین",
    "America/Toronto": "تورنتو",
    "Europe/London": "لندن",
    "Europe/Paris": "پاریس",
    "Europe/Istanbul": "استانبول",
    "Asia/Dubai": "دبی",
    "America/New_York": "نیویورک",
    "America/Los_Angeles": "لس‌آنجلس",
    "America/Vancouver": "ونکوور",
    "Australia/Sydney": "سیدنی",
    "UTC": "UTC",
}


def digits(text: str, locale: str) -> str:
    return to_persian_digits(text) if locale == "fa" else text


def zone_label(name: str, locale: str) -> str:
    if locale == "fa" and name in ZONE_NAMES_FA:
        return ZONE_NAMES_FA[name]
    return name.rsplit("/", 1)[-1].replace("_", " ")


def default_calendar(tz: str, locale: str) -> Calendar:
    """``Asia/Tehran`` or Persian ⇒ Jalali, otherwise Gregorian (spec §3 "منطقه‌ی زمانی و تقویم")."""
    return "jalali" if tz == "Asia/Tehran" or locale == "fa" else "gregorian"


def weekday_name(day: date, locale: str) -> str:
    return (WEEKDAYS_FA if locale == "fa" else WEEKDAYS_EN)[weekday_index(day)]


def date_text(day: date, cal: str = "jalali", locale: str = "fa", *, weekday: bool = True) -> str:
    """``چهارشنبه ۱۵ مهر ۱۴۰۵`` / ``Wednesday, 7 October 2026``."""
    if cal == "jalali":
        j = to_jalali(day)
        month = (MONTHS_FA if locale == "fa" else MONTHS_EN)[j.month - 1]
        core = f"{j.day} {month} {j.year}"
    else:
        month = (GREGORIAN_FA if locale == "fa" else GREGORIAN_EN)[day.month - 1]
        core = f"{day.day} {month} {day.year}"
    if weekday:
        sep = " " if locale == "fa" else ", "
        core = f"{weekday_name(day, locale)}{sep}{core}"
    return digits(core, locale)


def time_text(at: datetime, tz: str, locale: str = "fa") -> str:
    return digits(at.astimezone(zone(tz)).strftime("%H:%M"), locale)


def when_text(
    at: datetime, tz: str, cal: str = "jalali", locale: str = "fa", *, with_zone: bool = True
) -> str:
    """The full line a guest reads: date, time and the zone they are shown it in."""
    local = at.astimezone(zone(tz))
    day = date_text(local.date(), cal, locale)
    clock = digits(local.strftime("%H:%M"), locale)
    suffix = f" ({zone_label(tz, locale)})" if with_zone else ""
    if locale == "fa":
        return f"{day}، ساعت {clock}{suffix}"
    return f"{day}, {clock}{suffix}"


def both_zones(at: datetime, host_tz: str, guest_tz: str, locale: str = "fa") -> str:
    """``۱۵:۳۰ تهران = ۰۸:۰۰ تورنتو`` when the zones differ (spec §3)."""
    host = f"{time_text(at, host_tz, locale)} {zone_label(host_tz, locale)}"
    if host_tz == guest_tz:
        return host
    return f"{host} = {time_text(at, guest_tz, locale)} {zone_label(guest_tz, locale)}"


def jalali_iso(day: date) -> str:
    j = to_jalali(day)
    return f"{j.year:04d}-{j.month:02d}-{j.day:02d}"


__all__ = [
    "TEHRAN",
    "Calendar",
    "Locale",
    "both_zones",
    "date_text",
    "default_calendar",
    "digits",
    "jalali_iso",
    "time_text",
    "weekday_name",
    "when_text",
    "zone_label",
]
