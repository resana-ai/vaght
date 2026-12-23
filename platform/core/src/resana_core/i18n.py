import json
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from resana_core.kit.jalali import MONTHS_FA, gregorian_to_jalali
from resana_core.kit.text import to_fa_digits

LOCALES = ("en", "fa")
DEFAULT_LOCALE = "en"
_DIR = Path(__file__).parent / "web" / "locales"
_VAR = re.compile(r"\{(\w+)\}")
MONTHS_EN = (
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


@lru_cache
def catalog(locale: str) -> dict[str, str]:
    raw = json.loads((_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    flat: dict[str, str] = {}

    def walk(prefix: str, node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(f"{prefix}.{key}" if prefix else key, value)
        else:
            flat[prefix] = str(node)

    walk("", raw)
    return flat


def pick(*candidates: str | None) -> str:
    for candidate in candidates:
        if not candidate:
            continue
        for part in re.split(r"[\s,]+", candidate):
            code = part.split(";")[0].split("-")[0].strip().lower()
            if code in LOCALES:
                return code
    return DEFAULT_LOCALE


class Translator:
    def __init__(self, locale: str) -> None:
        self.locale = locale if locale in LOCALES else DEFAULT_LOCALE
        self._messages = catalog(self.locale)

    @property
    def dir(self) -> str:
        return "rtl" if self.locale == "fa" else "ltr"

    def __call__(self, key: str, **values: Any) -> str:
        template = self._messages.get(key) or catalog("en").get(key) or key

        def sub(match: re.Match[str]) -> str:
            value = values.get(match.group(1), match.group(0))
            return self.num(value) if isinstance(value, int) else str(value)

        return _VAR.sub(sub, template)

    def has(self, key: str) -> bool:
        return key in self._messages

    def num(self, value: int | float | str) -> str:
        text = f"{value:,}" if isinstance(value, int) else str(value)
        return to_fa_digits(text.replace(",", "٬")) if self.locale == "fa" else text

    def date(self, value: date | datetime | None, tz: str = "Asia/Tehran") -> str:
        if value is None:
            return ""
        day = value.astimezone(ZoneInfo(tz)).date() if isinstance(value, datetime) else value
        if self.locale == "fa":
            j = gregorian_to_jalali(day)
            return to_fa_digits(f"{j.day} {MONTHS_FA[j.month - 1]} {j.year}")
        return f"{MONTHS_EN[day.month - 1]} {day.day}, {day.year}"

    def datetime(self, value: datetime | None, tz: str = "Asia/Tehran") -> str:
        if value is None:
            return ""
        local = value.astimezone(ZoneInfo(tz))
        clock = local.strftime("%H:%M")
        if self.locale == "fa":
            return f"{self.date(local, tz)}، {to_fa_digits(clock)}"
        return f"{self.date(local, tz)}, {clock}"

    def money(self, amount_irr: int) -> str:
        toman = amount_irr // 10
        if self.locale == "fa":
            return f"{self.num(toman)} تومان"
        return f"{toman:,} toman"
