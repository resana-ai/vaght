"""Message texts (fa/en) for guests and hosts, one place (spec §3 "اعلان‌ها").

Messages are transactional only: no marketing, no newsletters. The SMS texts are fixed templates
that fit one 70-character Persian SMS part with the manage link; details live on the booking page.
The host's own note (up to 500 characters) goes to channels that allow free text (e-mail, Bale,
Telegram), never into an SMS.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from vaght_api.domain.display import date_text, digits, time_text, when_text, zone_label

SMS_MAX = 70


@dataclass(frozen=True, slots=True)
class Rendered:
    subject: str
    body: str  # plain text for sms, bale, telegram and the text part of an e-mail
    html: str | None = None


def _short_day(at: datetime, tz: str, cal: str, locale: str) -> str:
    local = at.astimezone(ZoneInfo(tz)).date()
    return date_text(local, cal, locale, weekday=False).rsplit(" ", 1)[0]  # "۱۵ مهر" without year


def _bare(url: str) -> str:
    """SMS links drop the scheme (clients still link them) so a text fits one 70-character part."""
    return url.removeprefix("https://").removeprefix("http://")


def render(kind: str, locale: str, channel: str, data: dict[str, Any]) -> Rendered:
    """``data`` keys: title, start, tz, cal, host, guest, manage_url (full), note, location, …"""
    start: datetime | None = data.get("start")
    tz = data.get("tz", "Asia/Tehran")
    cal = data.get("cal", "jalali")
    title = data.get("title", "")
    host = data.get("host", "")
    when = when_text(start, tz, cal, locale) if start else ""
    short = f"{_short_day(start, tz, cal, locale)} {time_text(start, tz, locale)}" if start else ""
    manage = data.get("manage_url", "")
    sms = channel == "sms"
    if sms:
        manage = _bare(manage)
    note = "" if sms or not data.get("note") else f"\n{data['note']}"
    fa = locale == "fa"
    where = ""
    if data.get("location_text") and not sms:
        where = f"\n{'مکان' if fa else 'Where'}: {data['location_text']}"

    if kind == "confirmed":
        if fa:
            text = (
                f"وقت ثبت شد: {short}\n{manage}"
                if sms
                else (
                    f"وقت شما با {host} ثبت شد.\n{title}\n{when}{where}{note}\nمدیریت وقت: {manage}"
                )
            )
            return Rendered(f"وقت شما ثبت شد: {title}", text)
        text = (
            f"Booked: {short}\n{manage}"
            if sms
            else (
                f"Your meeting with {host} is booked.\n{title}\n{when}{where}{note}\nManage it: {manage}"
            )
        )
        return Rendered(f"Booked: {title}", text)
    if kind == "requested":
        if fa:
            text = (
                f"درخواست وقت رسید: {short}\n{manage}"
                if sms
                else (
                    f"درخواست شما برای {host} فرستاده شد و منتظر تأیید اوست.\n{title}\n{when}{note}\n"
                    f"نتیجه را پیام می‌دهیم. پیگیری یا لغو: {manage}"
                )
            )
            return Rendered(f"در انتظار تأیید میزبان: {title}", text)
        text = (
            f"Requested: {short}\n{manage}"
            if sms
            else (
                f"Your request was sent to {host} and waits for approval.\n{title}\n{when}{note}\n"
                f"We will tell you the answer. Follow or cancel it: {manage}"
            )
        )
        return Rendered(f"Waiting for approval: {title}", text)
    if kind == "declined":
        if fa:
            text = (
                f"وقت {short} تأیید نشد.\n{manage}"
                if sms
                else f"میزبان وقت «{title}» ({when}) را تأیید نکرد.\nانتخاب زمان دیگر: {manage}"
            )
            return Rendered(f"وقت تأیید نشد: {title}", text)
        text = (
            f"Not approved: {short}\n{manage}"
            if sms
            else f"The host did not approve {title} ({when}).\nChoose another time: {manage}"
        )
        return Rendered(f"Request not approved: {title}", text)
    if kind == "reminder":
        lead = data.get("lead", "")
        if fa:
            text = (
                f"یادآوری وقت: {short}\n{manage}"
                if sms
                else (
                    f"یادآوری: {title} با {host} {lead}\n{when}{where}\nمی‌آیم / جابه‌جایی / لغو: {manage}"
                )
            )
            return Rendered(f"یادآوری وقت: {title}", text)
        text = (
            f"Reminder: {short}\n{manage}"
            if sms
            else (
                f"Reminder: {title} with {host} {lead}\n{when}{where}\nConfirm, move or cancel: {manage}"
            )
        )
        return Rendered(f"Reminder: {title}", text)
    if kind == "rescheduled":
        old = data.get("old_start")
        was = when_text(old, tz, cal, locale) if old else ""
        if fa:
            text = (
                f"وقت جابه‌جا شد: {short}\n{manage}"
                if sms
                else (f"وقت {title} جابه‌جا شد.\nقبلی: {was}\nجدید: {when}{where}\n{manage}")
            )
            return Rendered(f"جابه‌جایی وقت: {title}", text)
        text = (
            f"Moved: {short}\n{manage}"
            if sms
            else (f"{title} was moved.\nWas: {was}\nNow: {when}{where}\n{manage}")
        )
        return Rendered(f"Meeting moved: {title}", text)
    if kind == "cancelled":
        reason = data.get("reason_text", "")
        if fa:
            text = (
                f"وقت {short} لغو شد.\n{manage}"
                if sms
                else (
                    f"وقت {title} ({when}) لغو شد.{(chr(10) + reason) if reason else ''}\nرزرو دوباره: {manage}"
                )
            )
            return Rendered(f"لغو وقت: {title}", text)
        text = (
            f"Cancelled: {short}\n{manage}"
            if sms
            else (
                f"{title} ({when}) was cancelled.{(chr(10) + reason) if reason else ''}\nBook again: {manage}"
            )
        )
        return Rendered(f"Meeting cancelled: {title}", text)
    if kind == "reschedule_request":
        if fa:
            text = (
                f"زمان جدید انتخاب کنید\n{manage}"
                if sms
                else (
                    f"{host} از شما می‌خواهد زمان جدیدی برای «{title}» انتخاب کنید"
                    f"{(' — ' + data['reason_text']) if data.get('reason_text') else ''}.\n{manage}"
                )
            )
            return Rendered(f"درخواست جابه‌جایی: {title}", text)
        text = (
            f"Pick a new time\n{manage}"
            if sms
            else (f"{host} asks you to pick a new time for “{title}”.\n{manage}")
        )
        return Rendered(f"Please pick a new time: {title}", text)
    if kind == "link_invite":
        org = data.get("org", host)
        until = (
            date_text(data["expires"].astimezone(ZoneInfo(tz)).date(), cal, locale, weekday=False)
            if data.get("expires")
            else ""
        )
        if fa:
            text = (
                f"انتخاب وقت شما\n{manage}"
                if sms
                else (
                    f"{org} برای شما وقت «{title}» باز کرده است. زمان را تا {until} انتخاب کنید:\n{manage}"
                )
            )
            return Rendered(f"انتخاب وقت: {title}", text)
        text = (
            f"Pick a time\n{manage}"
            if sms
            else (f"{org} invites you to choose a time for “{title}” until {until}:\n{manage}")
        )
        return Rendered(f"Choose a time: {title}", text)
    if kind == "ask_attendance":  # host
        guest = data.get("guest", "")
        return Rendered(
            "مهمان آمد؟" if fa else "Did the guest show up?",
            f"جلسه‌ی «{title}» با {guest} تمام شد. مهمان آمد؟"
            if fa
            else f"“{title}” with {guest} ended. Did they come?",
        )
    if kind == "host_new_booking":
        guest = data.get("guest", "")
        return Rendered(
            "رزرو جدید" if fa else "New booking",
            f"{guest} وقت «{title}» را گرفت: {when}" if fa else f"{guest} booked “{title}”: {when}",
        )
    if kind == "host_request":
        guest = data.get("guest", "")
        return Rendered(
            "درخواست وقت منتظر پاسخ شماست" if fa else "A booking waits for your answer",
            f"{guest} برای «{title}» این زمان را خواسته است: {when}. تأیید یا رد کنید."
            if fa
            else f"{guest} asked for “{title}”: {when}. Approve or decline it.",
        )
    if kind == "host_unanswered":
        guest = data.get("guest", "")
        return Rendered(
            "درخواست بی‌پاسخ بسته شد" if fa else "An unanswered request was closed",
            f"زمان درخواست {guest} برای «{title}» ({when}) گذشت و بسته شد."
            if fa
            else f"The time {guest} asked for “{title}” ({when}) passed without an answer.",
        )
    if kind == "host_cancelled":
        guest = data.get("guest", "")
        return Rendered(
            "لغو رزرو" if fa else "Booking cancelled",
            f"{guest} وقت «{title}» ({when}) را لغو کرد."
            if fa
            else f"{guest} cancelled “{title}” ({when}).",
        )
    if kind == "host_rescheduled":
        guest = data.get("guest", "")
        return Rendered(
            "جابه‌جایی رزرو" if fa else "Booking moved",
            f"{guest} وقت «{title}» را به {when} برد."
            if fa
            else f"{guest} moved “{title}” to {when}.",
        )
    if kind == "host_conflict":
        return Rendered(
            "دو برنامه همزمان شد" if fa else "Calendar conflict",
            f"در تقویمتان برنامه‌ای همزمان با «{title}» ({when}) گذاشته شده است."
            if fa
            else f"A new event in your calendar overlaps “{title}” ({when}).",
        )
    if kind == "host_write_failed":
        return Rendered(
            "در تقویم ثبت نشد" if fa else "Not written to your calendar",
            f"رزرو «{title}» ({when}) در تقویمتان ثبت نشد. دوباره امتحان کنید یا فایل تقویم را دانلود کنید."
            if fa
            else f"“{title}” ({when}) could not be written to your calendar. Retry or use the ICS file.",
        )
    if kind == "host_closure":
        n = data.get("count", 0)
        cause = data.get("cause_text", "")
        return Rendered(
            "تعطیلی ناگهانی" if fa else "Sudden closure",
            f"تعطیلی ناگهانی ({cause}): {digits(str(n), locale)} رزرو شما در این روزهاست."
            if fa
            else f"Sudden closure ({cause}): {n} of your bookings are affected.",
        )
    if kind == "guest_closure_proposal":
        if fa:
            text = (
                f"تعطیلی؛ زمان جدید انتخاب کنید\n{manage}"
                if sms
                else (
                    f"به‌خاطر تعطیلی رسمی، {host} پیشنهاد می‌کند «{title}» را جابه‌جا کنید. زمان جدید انتخاب کنید:\n{manage}"
                )
            )
            return Rendered(f"پیشنهاد جابه‌جایی: {title}", text)
        text = (
            f"Closure: pick a new time\n{manage}"
            if sms
            else (
                f"Because of an official closure, {host} proposes moving “{title}”. Pick a new time:\n{manage}"
            )
        )
        return Rendered(f"Please pick a new time: {title}", text)
    if kind == "reassigned":
        if fa:
            text = (
                f"میزبان وقت شما عوض شد\n{manage}"
                if sms
                else (f"میزبان جلسه‌ی «{title}» عوض شد؛ زمان همان است.\n{when}\n{manage}")
            )
            return Rendered(f"تغییر میزبان: {title}", text)
        text = (
            f"Your host changed\n{manage}"
            if sms
            else (f"The host of “{title}” changed; the time is the same.\n{when}\n{manage}")
        )
        return Rendered(f"Host changed: {title}", text)
    if kind == "link_expiring":
        return Rendered(
            "مهلت لینک رو به پایان است" if fa else "Link about to expire",
            f"لینک «{title}» برای {data.get('who', 'مهمان')} تا ۲ ساعت دیگر تمام می‌شود."
            if fa
            else f"The link “{title}” for {data.get('who', 'the candidate')} expires in 2 hours.",
        )
    if kind == "link_expired":
        return Rendered(
            "مهلت لینک بدون رزرو تمام شد" if fa else "Link expired unused",
            f"لینک «{title}» بدون رزرو تمام شد. می‌توانید دوباره بفرستید."
            if fa
            else f"The link “{title}” expired unused. You can send it again.",
        )
    if kind == "link_preference":
        return Rendered(
            "زمان دیگری می‌خواهم" if fa else "None of these fits",
            f"مهمان برای «{title}» گفته چه وقت‌هایی آزاد است."
            if fa
            else f"The candidate sent preferred windows for “{title}”.",
        )
    if kind == "sms_quota":
        pct = data.get("percent", 80)
        return Rendered(
            "اعتبار پیامک" if fa else "SMS credit",
            f"{digits(str(pct), locale)}٪ پیامک‌های این ماه مصرف شد."
            if fa
            else f"{pct}% of this month's SMS allowance is used.",
        )
    return Rendered(kind, kind)


def fits_one_sms(text: str) -> bool:
    return len(text) <= SMS_MAX


_ = zone_label
