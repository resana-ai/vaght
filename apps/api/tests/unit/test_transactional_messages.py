"""Delivery channels keep appointment details private and localize the same meeting."""

from datetime import UTC, datetime, timedelta

import pytest

from vaght_api.services.messages import render

START = datetime(2026, 10, 3, 8, 0, tzinfo=UTC)
MANAGE = "https://schedule.example/manage/abc"
DATA = {
    "org": "Cedar",
    "title": "Product panel",
    "start": START,
    "old_start": START - timedelta(hours=1),
    "expires": START + timedelta(hours=12),
    "guest": "Guest Jane",
    "tz": "Asia/Tehran",
    "host": "Casey",
    "manage_url": MANAGE,
    "note": "Bring your design",
    "location_text": "Cedar 55",
    "reason_text": "Travel delay",
}


@pytest.mark.parametrize("locale", ["fa", "en"])
@pytest.mark.parametrize(
    "kind",
    [
        "confirmed",
        "requested",
        "declined",
        "reminder",
        "rescheduled",
        "cancelled",
        "reschedule_request",
        "link_invite",
        "guest_closure_proposal",
        "reassigned",
    ],
)
def test_guest_message_channel_boundaries(kind, locale):
    data = {**DATA, "cal": "jalali" if locale == "fa" else "gregorian"}
    sms = render(kind, locale, "sms", data)
    email = render(kind, locale, "email", data)
    assert sms.subject == email.subject
    assert sms.body.endswith(MANAGE.removeprefix("https://"))
    assert "https:" not in sms.body
    for label in ("org", "title", "host", "guest", "note", "location_text", "reason_text"):
        assert data[label] not in sms.body
    assert email.body.count(MANAGE) == 1
    assert data["title"] in email.body
    if kind in ("confirmed", "requested"):
        assert data["note"] in email.body
    if kind in ("confirmed", "reminder", "rescheduled"):
        assert data["location_text"] in email.body
    if kind == "cancelled":
        assert data["reason_text"] in email.body
    if kind == "link_invite":
        assert data["org"] in email.body
    if kind in ("confirmed", "requested", "declined", "reminder", "rescheduled", "cancelled"):
        expected = "۱۱:۳۰" if locale == "fa" else "11:30"
        assert expected in sms.body
        assert expected in email.body
    if kind == "rescheduled":
        assert ("۱۰:۳۰" if locale == "fa" else "10:30") in email.body


@pytest.mark.parametrize("locale", ["fa", "en"])
def test_host_copy_keeps_private_guest_registrations_out_of_calendar_alerts(locale):
    for kind in (
        "ask_attendance",
        "host_new_booking",
        "host_request",
        "host_unanswered",
        "host_cancelled",
        "host_rescheduled",
        "host_conflict",
        "host_write_failed",
        "link_expiring",
        "link_expired",
        "link_preference",
    ):
        notice = render(kind, locale, "email", DATA)
        assert DATA["title"] in notice.body
        assert notice.subject
        assert MANAGE not in notice.body
        personal = (
            kind.startswith("host_") and kind not in {"host_conflict", "host_write_failed"}
        ) or kind == "ask_attendance"
        assert (DATA["guest"] in notice.body) == personal
    warning = render("host_closure", locale, "email", {"count": 7, "cause_text": "Storm"})
    assert "Storm" in warning.body
    assert ("۷" if locale == "fa" else "7") in warning.body
