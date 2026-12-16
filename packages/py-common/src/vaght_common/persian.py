"""Persian text normalisation for storage, search and de-duplication.

Arabic letter forms (ي ك ة), Persian/Arabic digits, diacritics and the many zero-width and
space variants people paste from chat apps collapse to one canonical form, so «علي» and «علی»
match.
"""

import re
import unicodedata

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TO_PERSIAN = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_LETTERS = str.maketrans(
    {"ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه", "ؤ": "و", "إ": "ا", "أ": "ا"}
)
_DIACRITICS = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED]")
_ZW = re.compile(r"[\u200B\u200D\u2060\uFEFF]")
_ZWNJ_RUNS = re.compile(r"(\s*\u200C\s*)+")
_SPACES = re.compile(r"\s+")


def to_latin_digits(text: str) -> str:
    return text.translate(_DIGITS)


def to_persian_digits(text: str) -> str:
    return text.translate(_TO_PERSIAN)


def normalize_text(text: str) -> str:
    """Canonical Persian: unified letters, Latin digits, one ZWNJ, single spaces, no diacritics."""
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_LETTERS).translate(_DIGITS)
    text = _DIACRITICS.sub("", text)
    text = _ZW.sub("", text)
    text = _ZWNJ_RUNS.sub("\u200c", text)
    return _SPACES.sub(" ", text).strip()


def search_key(text: str) -> str:
    """Looser key for fuzzy matching: normalised, lower-cased, ZWNJ treated as a space."""
    return _SPACES.sub(" ", normalize_text(text).replace("\u200c", " ")).casefold().strip()
