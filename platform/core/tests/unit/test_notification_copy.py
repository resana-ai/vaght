"""Copy Core renders from a product's notification template: the recipient's language decides the
calendar (Jalali in Persian, Gregorian in English) and their time zone the clock."""

from datetime import UTC, datetime

from resana_core.services.notify import _copy, render_text

DATA = {"starts_at": "2026-12-08T10:30:00Z", "reply_by": "2026-12-10"}


def test_dates_follow_the_reader_language_and_time_zone() -> None:
    template = "{{ starts_at | datetime }} / {{ reply_by | date }} / {{ starts_at | date }}"
    assert render_text(template, DATA, locale="en", tz="Asia/Tehran") == (
        "December 8, 2026, 14:00 / December 10, 2026 / December 8, 2026"
    )
    assert render_text(template, DATA, locale="fa", tz="Asia/Tehran") == (
        "۱۷ آذر ۱۴۰۵، ۱۴:۰۰ / ۱۹ آذر ۱۴۰۵ / ۱۷ آذر ۱۴۰۵"
    )
    assert render_text("{{ starts_at | datetime }}", DATA, locale="en", tz="Europe/London") == (
        "December 8, 2026, 10:30"
    )


def test_a_moment_without_an_offset_is_the_reader_local_time() -> None:
    late = {"at": "2026-12-08T23:30:00", "moment": datetime(2026, 12, 8, 21, 0, tzinfo=UTC)}
    assert render_text("{{ at | datetime }}", late, locale="en", tz="Asia/Tehran") == (
        "December 8, 2026, 23:30"
    )
    # 21:00 UTC is already the next day in Tehran
    assert render_text("{{ moment | date }}", late, locale="en", tz="Asia/Tehran") == (
        "December 9, 2026"
    )


def test_a_value_that_is_not_a_date_prints_as_given() -> None:
    odd = {"when": "next Tuesday", "none": None}
    assert render_text("{{ when | date }}|{{ none | date }}", odd, locale="fa") == "next Tuesday|"
    assert render_text("{{ missing | datetime }}", {}, locale="en") == ""


def test_the_org_name_comes_from_core() -> None:
    spec = {"title": {"en": "At {{ org_name }}", "fa": "در {{ org_name }}"}}
    title, _, _ = _copy(
        spec, {"org_name": "Spoofed"}, "fa", product="pazira", template="x", org_name="فولاد کویر"
    )
    assert title == "در فولاد کویر"
    # with no org, a product's own value is kept
    title, _, _ = _copy(spec, {"org_name": "Kavir"}, "en", product="pazira", template="x")
    assert title == "At Kavir"
