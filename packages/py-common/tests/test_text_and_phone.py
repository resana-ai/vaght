import pytest

from vaght_common.persian import normalize_text, search_key, to_latin_digits, to_persian_digits
from vaght_common.phone import is_iranian_mobile, mask_phone, normalize_phone


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("09121234567", "+989121234567"),
        ("۰۹۱۲ ۱۲۳ ۴۵۶۷", "+989121234567"),
        ("٠٩١٢-١٢٣-٤٥٦٧", "+989121234567"),
        ("+98 912 123 4567", "+989121234567"),
        ("0098 912 123 4567", "+989121234567"),
        ("989121234567", "+989121234567"),
        ("9121234567", "+989121234567"),
        ("+98 0912 123 4567", "+989121234567"),
        ("+44 20 7946 0958", "+442079460958"),
        ("12345", None),
        ("not a phone", None),
    ],
)
def test_normalize_phone(raw: str, expected: str | None) -> None:
    assert normalize_phone(raw) == expected


def test_iranian_mobile_and_mask() -> None:
    assert is_iranian_mobile("+989121234567")
    assert not is_iranian_mobile("+442079460958")
    assert mask_phone("+989121234567") == "0912•••4567"


def test_normalize_text() -> None:
    assert normalize_text("  علي   كريمي ۱۲ ") == "علی کریمی 12"
    assert normalize_text("می\u200c\u200cخواهم") == "می\u200cخواهم"
    assert normalize_text("كتاب\u0650") == "کتاب"
    assert normalize_text("همه\u200b") == "همه"
    assert search_key("Sina  RAHIMI") == "sina rahimi"
    assert search_key("می\u200cخواهم") == "می خواهم"


def test_digits() -> None:
    assert to_latin_digits("۱۲۳٤") == "1234"
    assert to_persian_digits("2026") == "۲۰۲۶"
