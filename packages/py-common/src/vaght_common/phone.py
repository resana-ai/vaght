"""Phone numbers in E.164.

Iranian mobiles are typed in every shape: ۰۹۱۲…، 0912…، +98 912…، 0098912…
"""

import re

from vaght_common.persian import to_latin_digits

_IR_MOBILE = re.compile(r"^\+989\d{9}$")
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(raw: str) -> str | None:
    """Return the number in E.164 (``+989121234567``) or ``None`` if it cannot be a phone number."""
    digits = re.sub(r"[\s\-().\u200C\u200E\u200F]", "", to_latin_digits(raw.strip()))
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("+"):
        candidate = digits
    elif digits.startswith("09") and len(digits) == 11:
        candidate = "+98" + digits[1:]
    elif digits.startswith("9") and len(digits) == 10:
        candidate = "+98" + digits
    elif digits.startswith("98") and len(digits) == 12:
        candidate = "+" + digits
    else:
        return None
    if candidate.startswith("+980"):  # "+98 0912…" — a leading trunk zero after the country code
        candidate = "+98" + candidate[4:]
    return candidate if _E164.match(candidate) else None


def is_iranian_mobile(e164: str) -> bool:
    return bool(_IR_MOBILE.match(e164))


def mask_phone(e164: str) -> str:
    """``+989121234567`` → ``0912•••4567`` for messages that must not leak the full number."""
    local = "0" + e164[3:] if e164.startswith("+98") else e164
    return f"{local[:4]}•••{local[-4:]}"
