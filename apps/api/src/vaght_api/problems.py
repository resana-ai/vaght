"""Vaght's RFC 9457 problem types (spec §6 "کدهای خطا") with fa/en titles.

``type`` is ``https://vaght.resana.ai/problems/<slug>``; ``code`` is the slug with underscores.
Titles are short and plain for guests on a phone; ``detail`` carries the specific reason. A guest
never gets the reason a time is not offered (``availability/explain`` is for hosts).
"""

from typing import Any

from vaght_api.errors import Problem
from vaght_api.i18n import register_titles

TITLES: dict[str, dict[str, str]] = {
    "slot-unavailable": {"fa": "این زمان دیگر آزاد نیست", "en": "This time is no longer available"},
    "slot-reservation-expired": {
        "fa": "مهلت نگه‌داشتن این زمان تمام شد؛ دوباره انتخاب کنید",
        "en": "The temporary hold on this time ended; pick a time again",
    },
    "outside-booking-window": {
        "fa": "این زمان هنوز برای رزرو باز نیست یا خیلی نزدیک است",
        "en": "This time is outside the bookable range",
    },
    "cap-reached": {
        "fa": "رزروهای آن روز یا هفته پر شده است",
        "en": "The daily or weekly limit is reached",
    },
    "otp-required": {
        "fa": "برای ادامه، موبایلتان را با کد تأیید کنید",
        "en": "Confirm your phone with a code to continue",
    },
    "otp-invalid": {"fa": "کد تأیید درست نیست یا منقضی شده", "en": "Invalid or expired code"},
    "otp-rate-limited": {
        "fa": "زیاد کد خواسته‌اید؛ کمی بعد دوباره امتحان کنید",
        "en": "Too many code requests",
    },
    "open-booking-limit": {
        "fa": "همین حالا چند رزرو با این میزبان دارید",
        "en": "You already have the maximum number of open bookings with this host",
    },
    "self-service-cutoff": {
        "fa": "مهلت جابه‌جایی یا لغو گذشته؛ با میزبان هماهنگ کنید",
        "en": "The change deadline has passed; contact the host",
    },
    "reschedule-limit": {
        "fa": "دیگر نمی‌توانید این وقت را جابه‌جا کنید",
        "en": "No more reschedules are allowed",
    },
    "link-unavailable": {
        "fa": "این لینک دیگر کار نمی‌کند؛ از میزبان لینک جدید بخواهید",
        "en": "This link has expired, been used or been revoked",
    },
    "hold-limit": {
        "fa": "بیشتر از این نمی‌توان زمان نگه داشت",
        "en": "The limit of held times is reached",
    },
    "calendar-stale": {
        "fa": "تقویم یکی از اعضا به‌روز نیست؛ کمی بعد دوباره امتحان کنید",
        "en": "A required member's calendar data is out of date",
    },
    "computation-timeout": {
        "fa": "پیدا کردن زمان‌ها طول کشید؛ دوباره امتحان کنید",
        "en": "Computing times took too long; try again",
    },
    "username-unavailable": {
        "fa": "این آدرس را کس دیگری گرفته یا مجاز نیست",
        "en": "This address is unavailable",
    },
    "agent-bookings-disabled": {
        "fa": "این نوع جلسه را دستیار هوشمند نمی‌تواند رزرو کند",
        "en": "Booking through an assistant is turned off for this meeting type",
    },
    "invalid-transition": {
        "fa": "الان نمی‌شود این کار را انجام داد",
        "en": "Not allowed in the current status",
    },
    "human-action-required": {
        "fa": "این کار را باید خودتان انجام دهید، نه دستیار هوشمند",
        "en": "A person must do this",
    },
    "plan-limit-reached": {"fa": "به سقف پلن رسیده‌اید", "en": "Plan limit reached"},
    "two-person-rule": {
        "fa": "یک نفر دیگر باید آن را منتشر کند",
        "en": "A second person must publish this",
    },
    "no-show-window": {
        "fa": "الان نمی‌توانید غیبت را ثبت یا پاک کنید",
        "en": "Outside the window for marking a no-show",
    },
    "integration-unavailable": {
        "fa": "این تقویم را هنوز نمی‌توان وصل کرد",
        "en": "This calendar cannot be connected right now",
    },
    "calendar-not-connected": {
        "fa": "تقویم متصل نیست",
        "en": "The calendar is not connected",
    },
    "location-not-allowed": {
        "fa": "سازمان شما این محل جلسه را بسته است",
        "en": "This location type is not allowed by the organisation",
    },
    "sohbat-unavailable": {
        "fa": "اتاق صحبت فعال نیست. محل دیگری انتخاب کنید.",
        "en": "Sohbat rooms are disabled. Choose another meeting location.",
    },
    "guest-data-deleted": {
        "fa": "اطلاعات مهمان حذف شده است",
        "en": "The guest's data was deleted",
    },
    "challenge-required": {
        "fa": "برای ادامه، نشان دهید ربات نیستید",
        "en": "Solve the security challenge to continue",
    },
}
register_titles(TITLES)


def not_found(what: str = "Not found") -> Problem:
    return Problem(404, "not-found", what)


def invalid_transition(current: str, target: str, **extra: Any) -> Problem:
    return Problem(
        409,
        "invalid-transition",
        "Not allowed in the current status",
        f"{current} → {target}",
        current=current,
        target=target,
        **extra,
    )


def human_required() -> Problem:
    return Problem(403, "human-action-required", "A person must do this", requires_human=True)
