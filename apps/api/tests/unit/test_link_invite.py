"""The message that carries a booking link says until when it works, in the guest's own calendar."""

from datetime import UTC, datetime

import pytest

from vaght_api.services.messages import render


@pytest.mark.parametrize("channel", ["sms", "email"])
@pytest.mark.parametrize(
    ("locale", "cal", "says"),
    [("fa", "jalali", "۱۲ مهر ۱۴۰۵"), ("en", "gregorian", "4 October 2026")],
)
def test_the_link_message_is_written_in_both_calendars(
    channel: str, locale: str, cal: str, says: str
) -> None:
    ends = datetime(2026, 10, 3, 22, 0, tzinfo=UTC)  # already the next day in Tehran
    data = {
        "title": "گفت‌وگو",
        "org": "نوآوران",
        "manage_url": "https://vaght.example/l/abc",
        "expires": ends,
    }
    text = render("link_invite", locale, channel, {**data, "cal": cal, "tz": "Asia/Tehran"})
    assert "vaght.example/l/abc" in text.body
    assert channel == "sms" or says in text.body
