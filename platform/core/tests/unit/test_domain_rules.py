import io
import zipfile
from datetime import UTC, date, datetime

import pytest

from resana_core.errors import ProblemError
from resana_core.models import CalendarEvent
from resana_core.services.ai import Masker
from resana_core.services.calendar import ics_document
from resana_core.services.files import DOCX, sniff
from resana_core.services.holidays import _hijri_to_gregorian
from resana_core.services.orgs import valid_national_id
from resana_core.services.webhooks import _public_address


def test_legal_national_ids_use_the_check_digit() -> None:
    assert valid_national_id("10103865438")
    assert valid_national_id("۱۰۱۰۳۸۶۵۴۳۸")
    assert valid_national_id("10865432101")
    assert not valid_national_id("10103865437")
    assert not valid_national_id("11111111111")
    assert not valid_national_id("1010386543")


def test_masker_hides_iranian_identifiers_and_restores_them() -> None:
    masker = Masker.new()
    text = (
        "تماس: ۰۹۱۲۳۴۵۶۷۸۹ یا sara@example.com، کد ملی 0499370899، شبا IR062960000000100324200001"
    )
    masked = masker.mask(text)
    assert "09123456789" not in masked
    assert "sara@example.com" not in masked
    assert "0499370899" not in masked
    assert "[PHONE_" in masked
    assert "[EMAIL_" in masked
    assert "[NATIONAL_ID_" in masked
    assert "[IBAN_" in masked
    restored = masker.unmask({"summary": [masked]})
    assert "sara@example.com" in restored["summary"][0]
    assert restored["summary"][0] == text  # originals come back exactly, Persian digits too


def test_masker_leaves_numbers_that_are_not_national_ids() -> None:
    masker = Masker.new()
    assert masker.mask("سفارش 1234567890 ثبت شد") == "سفارش 1234567890 ثبت شد"


def _zip(names: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as bundle:
        for name in names:
            bundle.writestr(name, "x")
    return buf.getvalue()


@pytest.mark.parametrize(
    ("data", "declared", "expected"),
    [
        (b"%PDF-1.7\n...", "application/pdf", "application/pdf"),
        (b"\x89PNG\r\n\x1a\n\x00\x00", "image/png", "image/png"),
        (_zip(["word/document.xml", "[Content_Types].xml"]), DOCX, DOCX),
        (_zip(["cv/a.docx", "cv/b.pdf"]), "application/zip", "application/zip"),
        (b"PK\x03\x04broken", "application/zip", None),
        ("سلام دنیا".encode(), "text/plain", "text/plain"),
        (b"BEGIN:VCALENDAR\r\n", "text/calendar; charset=utf-8", "text/calendar"),
        (b"MZ\x90\x00\x03\x00\x00\x00", "application/pdf", None),
    ],
)
def test_sniffing_trusts_content_not_the_declared_type(
    data: bytes, declared: str, expected: str | None
) -> None:
    assert sniff(data, declared) == expected


def test_lunar_day_thirty_falls_back_to_the_last_day_of_short_months() -> None:
    assert _hijri_to_gregorian(1448, 1, 10) is not None
    shortened = _hijri_to_gregorian(1448, 2, 30)
    assert shortened is not None
    assert isinstance(shortened, date)


def test_ics_invite_is_rfc5545_folded_and_escaped() -> None:
    event = CalendarEvent(
        id="cal_1",
        uid="cal_1@resana.test",
        sequence=2,
        org_id="org_1",
        product="kadr",
        title="مصاحبه‌ی فنی; بک‌اند, پایتون",
        description="سلام\nلینک جلسه پایین است",
        starts_at=datetime(2026, 10, 12, 6, 30, tzinfo=UTC),
        ends_at=datetime(2026, 10, 12, 7, 30, tzinfo=UTC),
        meeting_url="https://meet.jit.si/kadr-abc",
        location=None,
        status="confirmed",
    )
    body = ics_document(
        event,
        method="REQUEST",
        organizer=("sara@diginow.example", "سارا"),
        attendees=[("maryam@diginow.example", "مریم کاظمی")],
        domain="resana.test",
    )
    assert body.startswith("BEGIN:VCALENDAR\r\n")
    assert body.endswith("END:VCALENDAR\r\n")
    assert "METHOD:REQUEST" in body
    assert "DTSTART:20261012T063000Z" in body
    assert "SEQUENCE:2" in body
    assert r"\;" in body
    assert r"\," in body
    assert r"\n" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    unfolded = body.replace("\r\n ", "")
    assert "ATTENDEE;CN=مریم کاظمی" in unfolded


@pytest.mark.anyio
async def test_webhooks_refuse_private_and_unresolvable_hosts() -> None:
    with pytest.raises(ProblemError) as private:
        await _public_address("127.0.0.1", allow_private=False)
    assert private.value.code == "webhook_private_address"
    with pytest.raises(ProblemError):
        await _public_address("10.1.2.3", allow_private=False)
    await _public_address("127.0.0.1", allow_private=True)
    with pytest.raises(ProblemError) as missing:
        await _public_address("no-such-host.invalid", allow_private=False)
    assert missing.value.code == "webhook_unresolvable"
