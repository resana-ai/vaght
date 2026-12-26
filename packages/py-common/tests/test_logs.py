import json
import logging

import pytest
import structlog

from vaght_common.logs import MASK, configure_logging, redact


def test_sensitive_keys_are_masked() -> None:
    event = redact(None, "info", {"event": "login", "phone": "09121234567", "Token": "abc"})
    assert event == {"event": "login", "phone": MASK, "Token": MASK}


def test_personal_data_is_scrubbed_from_values() -> None:
    event = redact(
        None,
        "info",
        {
            "event": "sms failed for 09121234567 and +989351112233",
            "detail": {"note": "mail sara@example.com", "email": "x@y.z", "ids": ["0012345678"]},
            "iban": "IR820540102680020817909002",
            "count": 3,
        },
    )
    assert "0912" not in event["event"]
    assert "98935" not in event["event"]
    assert event["detail"] == {"note": f"mail {MASK}", "email": MASK, "ids": [MASK]}
    assert event["iban"] == MASK
    assert event["count"] == 3


def test_ids_and_codes_survive() -> None:
    event = redact(None, "info", {"event": "ok", "referral_id": "ref_01JABCDEF", "status": 201})
    assert event == {"event": "ok", "referral_id": "ref_01JABCDEF", "status": 201}


def test_configured_logger_never_renders_a_phone(capsys: object) -> None:
    configure_logging("INFO")
    structlog.reset_defaults()
    configure_logging("INFO")
    structlog.get_logger().info("candidate_contacted", target="۰۹۱۲ = 09121234567")
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    line = json.loads(out.strip().splitlines()[-1])
    assert "09121234567" not in line["target"]


def test_outbound_http_lines_only_at_debug() -> None:
    configure_logging("INFO")
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.WARNING
    configure_logging("DEBUG")
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.DEBUG
    configure_logging("INFO")


def test_a_traceback_shows_no_local_value(capsys: pytest.CaptureFixture[str]) -> None:
    structlog.reset_defaults()
    configure_logging("INFO")
    held = "a-value-only-the-program-holds"
    for write in (structlog.get_logger().exception, logging.getLogger("some.library").exception):
        try:
            [].pop(len(held))
        except IndexError:
            write("job_failed")
        shown = capsys.readouterr()
        text = shown.out + shown.err  # the standard library's lines go to stderr
        assert "job_failed" in text and "IndexError" in text
        assert held not in text
