"""Text files in the encodings Iranian offices save them in: UTF-8, UTF-16 with a byte-order mark
(Excel's "Unicode Text") and Windows-1256 (Excel's "CSV (Comma delimited)" on Persian Windows).

tests/fixtures/members-excel-cp1256.csv is a member list as Excel saves it there: code page 1256,
CRLF line ends, no byte-order mark, the zero-width non-joiner as 0x9D and the Arabic yeh in place
of the Persian one (code page 1256 has no U+06CC). members-excel-unicode.txt is the same list as
Excel's "Unicode Text": UTF-16LE with a byte-order mark, tab-separated.

Core records the encoding and keeps the bytes; readers decode with ``text_in``/``text_of``."""

import codecs
from pathlib import Path

import pytest

from resana_core.errors import ProblemError
from resana_core.models import StoredFile
from resana_core.services.files import decode_text, media_type, sniff, text_in, text_of

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CP1256 = (FIXTURES / "members-excel-cp1256.csv").read_bytes()
UTF16 = (FIXTURES / "members-excel-unicode.txt").read_bytes()


def test_a_windows_1256_csv_reads_as_persian_text() -> None:
    with pytest.raises(UnicodeDecodeError):
        CP1256.decode("utf-8")
    decoded = decode_text(CP1256, "text/csv")
    assert decoded is not None
    text, encoding = decoded
    assert encoding == "windows-1256"
    header, first, second, *_ = text.split("\r\n")
    assert header.split(",")[:2] == ["نام", "نام خانوادگي"]
    assert first.split(",")[:2] == ["علي", "رضايي"]
    assert "مي‌خواهد" in second  # the zero-width non-joiner survives
    assert sniff(CP1256, "text/csv") == "text/csv"
    assert sniff(CP1256, "text/csv; charset=windows-1256") == "text/csv"
    assert sniff(CP1256, "application/csv") == "text/csv"


def test_windows_1256_is_only_guessed_for_csv_and_plain_text() -> None:
    assert decode_text(CP1256, "text/plain") is not None
    assert decode_text(CP1256, "application/json") is None
    assert sniff(CP1256, "application/json") is None
    assert sniff(CP1256, "application/octet-stream") is None


def test_utf16_with_a_byte_order_mark_is_text() -> None:
    decoded = decode_text(UTF16, "text/plain")
    assert decoded is not None
    text, encoding = decoded
    assert encoding == "utf-16le"
    assert text.split("\r\n")[0].split("\t")[:2] == ["نام", "نام خانوادگی"]
    assert sniff(UTF16, "text/plain") == "text/plain"
    big_endian = codecs.BOM_UTF16_BE + text.encode("utf-16-be")
    assert decode_text(big_endian, "text/csv") == (text, "utf-16be")


def test_utf8_with_and_without_a_byte_order_mark() -> None:
    text = "نام,شهر\r\nعلی,تهران\r\n"
    assert decode_text(text.encode(), "text/csv") == (text, "utf-8")
    assert decode_text(codecs.BOM_UTF8 + text.encode(), "text/csv") == (text, "utf-8-sig")
    # a long file whose multi-byte character straddles any fixed-size prefix is still UTF-8
    long = ("a" * 65535 + "ی\n") * 3
    assert decode_text(long.encode(), "text/csv") == (long, "utf-8")


@pytest.mark.parametrize(
    "data",
    [
        "café, naïve, crème brûlée\r\n".encode("latin-1"),  # Latin-1, not Persian
        bytes(range(1, 256)) * 4,  # binary noise: control characters
        b"\xff\xfe" + b"\x00\xd8" * 8,  # a UTF-16 mark before unpaired surrogates
        b"\xff\xfe\x07\x00\x08\x00",  # a UTF-16 mark before control characters
    ],
)
def test_bytes_that_do_not_read_as_text_are_refused(data: bytes) -> None:
    assert decode_text(data, "text/csv") is None
    assert sniff(data, "text/csv") is None


PAYROLL = "کد پرسنلی,نام,خالص پرداختی\r\n1001,علی,162350000\r\n"


@pytest.mark.parametrize(
    ("data", "encoding"),
    [
        (codecs.BOM_UTF8 + PAYROLL.encode(), "utf-8-sig"),
        (PAYROLL.encode(), "utf-8"),
        (codecs.BOM_UTF16_LE + PAYROLL.encode("utf-16-le"), "utf-16le"),
        (codecs.BOM_UTF16_BE + PAYROLL.encode("utf-16-be"), "utf-16be"),
        (PAYROLL.replace("ی", "ي").encode("cp1256"), "windows-1256"),
    ],
)
def test_stored_bytes_are_read_in_the_encoding_they_arrived_in(data: bytes, encoding: str) -> None:
    detected = decode_text(data, "text/csv")
    assert detected is not None
    assert detected[1] == encoding
    text = text_in(data, encoding)
    assert not text.startswith("\ufeff")
    assert text.replace("ي", "ی") == PAYROLL
    assert text_in(data, None, "text/csv") == text  # without a record, detected as at upload


def test_text_stored_re_encoded_as_utf8_is_still_read() -> None:
    # for a while after migration 0014 Core stored text as UTF-8 and recorded the original
    utf8 = CP1256.decode("cp1256").encode("utf-8")
    assert text_in(utf8, "windows-1256") == CP1256.decode("cp1256")
    assert text_in(UTF16[2:].decode("utf-16-le").encode(), "utf-16le").startswith("نام\t")
    assert text_in(PAYROLL.encode(), "utf-8-sig") == PAYROLL


def test_downloads_name_the_stored_charset_and_binary_is_not_text() -> None:
    def stored(content_type: str, encoding: str | None) -> StoredFile:
        return StoredFile(content_type=content_type, source_encoding=encoding)

    assert media_type(stored("text/csv", "windows-1256")) == "text/csv; charset=windows-1256"
    assert media_type(stored("text/plain", "utf-16le")) == "text/plain; charset=utf-16"
    assert media_type(stored("text/csv", "utf-8-sig")) == "text/csv; charset=utf-8"
    assert media_type(stored("image/jpeg", None)) == "image/jpeg"
    with pytest.raises(ProblemError) as refused:
        text_of(stored("image/jpeg", None), b"\xff\xd8\xff")
    assert refused.value.status == 415
