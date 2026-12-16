"""CloudEvents 1.0 (structured JSON) for Resana events: ``<product>.<entity>.<verb>``.

Event data carries ids and status enums only — never personal data (README §7).
"""

import json
from datetime import UTC, datetime
from typing import Any

from vaght_common.ids import new_id

SPEC_VERSION = "1.0"


def make_event(
    *,
    type: str,
    source: str,
    subject: str,
    data: dict[str, Any],
    tenant_id: str | None = None,
    event_id: str | None = None,
    time: datetime | None = None,
) -> dict[str, Any]:
    """Build a CloudEvent envelope; ``tenant_id`` routes customer webhooks to the right org."""
    if type.count(".") < 2:
        raise ValueError(f"event type must look like <product>.<entity>.<verb>: {type}")
    event: dict[str, Any] = {
        "specversion": SPEC_VERSION,
        "id": event_id or new_id("evt"),
        "source": source,
        "type": type,
        "subject": subject,
        "time": (time or datetime.now(UTC)).isoformat().replace("+00:00", "Z"),
        "datacontenttype": "application/json",
        "data": data,
    }
    if tenant_id is not None:
        event["tenantid"] = tenant_id
    return event


def topic_of(event_type: str) -> str:
    """Topic per entity: ``moaref.referral.submitted`` → ``moaref.referral``."""
    return event_type.rsplit(".", 1)[0]


def dumps(event: dict[str, Any]) -> bytes:
    return json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()


def loads(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("specversion") != SPEC_VERSION:
        raise ValueError("not a CloudEvents 1.0 structured event")
    return value
