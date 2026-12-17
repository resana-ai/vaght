"""fa/en text for problem titles (RFC 9457). ``type`` and ``code`` are never translated."""

from collections.abc import Mapping

from fastapi import Request

TITLES: dict[str, dict[str, str]] = {
    "unauthenticated": {"fa": "ابتدا وارد شوید", "en": "Authentication required"},
    "invalid-token": {
        "fa": "دوباره وارد شوید؛ مدت ورودتان تمام شده است",
        "en": "Invalid or expired token",
    },
    "insufficient-scope": {"fa": "این دسترسی به برنامه داده نشده است", "en": "Missing scope"},
    "org-required": {"fa": "اول سازمانتان را انتخاب کنید", "en": "Organization header required"},
    "forbidden": {"fa": "اجازه‌ی این کار را ندارید", "en": "Not allowed"},
    "human-only": {
        "fa": "این کار فقط با اقدام خود شما انجام می‌شود",
        "en": "Only a person can do this",
    },
    "not-found": {"fa": "پیدا نشد", "en": "Not found"},
    "validation-error": {"fa": "اطلاعات واردشده معتبر نیست", "en": "Invalid input"},
    "version-conflict": {"fa": "این مورد را کس دیگری تغییر داده است", "en": "Resource changed"},
    "precondition-required": {
        "fa": "صفحه را تازه کنید و دوباره امتحان کنید",
        "en": "If-Match header required",
    },
    "idempotency-key-reused": {
        "fa": "این درخواست قبلاً با اطلاعات دیگری فرستاده شده است",
        "en": "Idempotency-Key reused",
    },
    "idempotency-in-progress": {
        "fa": "درخواست قبلی هنوز در حال انجام است",
        "en": "Request still in progress",
    },
    "plan-limit-reached": {"fa": "به سقف پلن رسیده‌اید", "en": "Plan limit reached"},
    "rate-limited": {
        "fa": "درخواست‌ها بیش از حد است؛ کمی بعد دوباره تلاش کنید",
        "en": "Too many requests",
    },
    "conflict": {"fa": "این کار با وضعیت فعلی ممکن نیست", "en": "Conflict with the current state"},
    "upstream-unavailable": {
        "fa": "سرویس رسانا موقتاً در دسترس نیست",
        "en": "Resana Core is unavailable",
    },
}


def register_titles(titles: Mapping[str, Mapping[str, str]]) -> None:
    """Products add their own problem slugs (e.g. ``duplicate-referral``) at import time."""
    for slug, by_lang in titles.items():
        TITLES[slug] = dict(by_lang)


def request_language(request: Request) -> str:
    header = request.headers.get("accept-language", "fa").lower()
    return "en" if header.startswith("en") else "fa"


def title_for(slug: str, language: str, fallback: str) -> str:
    return TITLES.get(slug, {}).get(language, fallback)
