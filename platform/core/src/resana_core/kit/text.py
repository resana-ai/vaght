import re
import unicodedata
from dataclasses import dataclass

ZWNJ = "‌"

_CHAR_MAP = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ے": "ی",
        "ك": "ک",
        "ة": "ه",
        "ۀ": "ه",
        "أ": "ا",
        "إ": "ا",
        "ٱ": "ا",
        "ؤ": "و",
        "ئ": "ی",
        "ـ": None,
        "‍": None,
        "‏": None,
        "‎": None,
        "﻿": None,
    }
)

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TO_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭ]")
_SPACES = re.compile(r"\s+")


def to_ascii_digits(text: str) -> str:
    return text.translate(_DIGITS)


def to_fa_digits(text: str) -> str:
    return text.translate(_TO_FA_DIGITS)


def normalize_fa(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_CHAR_MAP).translate(_DIGITS)
    text = _DIACRITICS.sub("", text)
    text = re.sub(f"{ZWNJ}+", ZWNJ, text)
    text = re.sub(rf"\s*{ZWNJ}\s*", ZWNJ, text)
    return _SPACES.sub(" ", text).strip()


def search_key(text: str) -> str:
    return _SPACES.sub(" ", normalize_fa(text).replace(ZWNJ, " ").casefold()).strip()


def compact_key(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", search_key(text))


_FA_TO_LATIN = {
    "ا": "a",
    "آ": "a",
    "ب": "b",
    "پ": "p",
    "ت": "t",
    "ث": "s",
    "ج": "j",
    "چ": "ch",
    "ح": "h",
    "خ": "kh",
    "د": "d",
    "ذ": "z",
    "ر": "r",
    "ز": "z",
    "ژ": "zh",
    "س": "s",
    "ش": "sh",
    "ص": "s",
    "ض": "z",
    "ط": "t",
    "ظ": "z",
    "ع": "a",
    "غ": "gh",
    "ف": "f",
    "ق": "gh",
    "ک": "k",
    "گ": "g",
    "ل": "l",
    "م": "m",
    "ن": "n",
    "و": "v",
    "ه": "h",
    "ی": "i",
    "ء": "",
}

_SKELETON_RULES: tuple[tuple[str, str], ...] = (
    ("kh", "x"),
    ("gh", "q"),
    ("ch", "c"),
    ("sh", "$"),
    ("zh", "j"),
    ("th", "s"),
    ("ph", "f"),
    ("w", "v"),
    ("ck", "k"),
    ("c", "k"),
    ("q", "q"),
    ("dh", "z"),
    ("x", "x"),
    ("$", "$"),
)


def transliterate(text: str) -> str:
    out: list[str] = []
    for ch in normalize_fa(text):
        if ch == ZWNJ:
            continue
        out.append(_FA_TO_LATIN.get(ch, ch))
    return "".join(out).casefold()


def phonetic_skeleton(text: str) -> str:
    words = []
    for word in search_key(text).split(" "):
        latin = transliterate(word) if re.search("[؀-ۿ]", word) else word
        latin = re.sub(r"[^a-z$]", "", latin)
        for src, dst in _SKELETON_RULES:
            latin = latin.replace(src, dst)
        skeleton = re.sub(r"[aeiouy]", "", latin)
        skeleton = re.sub(r"(.)\1+", r"\1", skeleton)
        if skeleton:
            words.append(skeleton)
    return " ".join(words)


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(value: str) -> str | None:
    email = to_ascii_digits(value).strip().casefold()
    return email if _EMAIL_RE.match(email) else None


def normalize_phone(value: str, default_region: str = "IR") -> str | None:
    digits = re.sub(r"[^\d+]", "", to_ascii_digits(value))
    if not digits:
        return None
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("+"):
        rest = digits[1:]
        if not rest.isdigit() or not 8 <= len(rest) <= 15:
            return None
        if rest.startswith("98") and len(rest) != 12:
            return None
        return "+" + rest
    if default_region != "IR":
        return None
    if digits.startswith("98") and len(digits) == 12:
        return "+" + digits
    if digits.startswith("0") and len(digits) == 11:
        return "+98" + digits[1:]
    if digits.startswith("9") and len(digits) == 10:
        return "+98" + digits
    return None


def first_name(full_name: str) -> str:
    parts = normalize_fa(full_name).split(" ")
    return parts[0] if parts else ""


def detect_locale(text: str, default: str = "en") -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return default
    persian = sum(1 for c in letters if "\u0600" <= c <= "\u06ff")
    return "fa" if persian / len(letters) >= 0.3 else "en"


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def mask_phone(phone: str) -> str:
    return phone[:4] + "*****" + phone[-2:] if len(phone) > 6 else "***"


_GSM = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_EXT = set("^{}\\[~]|€")


@dataclass(frozen=True, slots=True)
class SmsCount:
    encoding: str
    characters: int
    parts: int


def sms_parts(text: str) -> SmsCount:
    if all(ch in _GSM or ch in _GSM_EXT for ch in text):
        length = sum(2 if ch in _GSM_EXT else 1 for ch in text)
        single, multi, enc = 160, 153, "gsm7"
    else:
        length = len(text.encode("utf-16-le")) // 2
        single, multi, enc = 70, 67, "ucs2"
    parts = 1 if length <= single else -(-length // multi)
    return SmsCount(enc, length, parts if length else 0)
