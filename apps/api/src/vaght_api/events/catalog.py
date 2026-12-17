"""JSON Schema of every event this product publishes (``contracts/events/``, attached to releases).

Each entry maps a CloudEvents ``type`` to the Pydantic model of its ``data``. Payloads carry ids,
statuses and enums only: never a name, phone number, e-mail, answer, meeting link or even the
time of the meeting (spec §9 "محتوای رویدادها"). Consumers read what they need with
``GET /v1/bookings/{id}`` using their own permissions, and ``external_ref`` comes back unchanged.

    python -m vaght_api.events.catalog contracts/events
"""

import json
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class EventData(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BookingCreated(EventData):
    """A booking was confirmed (Kadr and Niroo put it in the pipeline, Sohbat makes a live
    session, Core shows a meeting card)."""

    booking_id: str
    tenant_id: str
    event_type_id: str
    host_ids: list[str]
    location_kind: str
    source: Literal["page", "link", "embed", "mcp", "api", "manual"]
    external_ref: str | None = None
    guest_resana_user_id: str | None = None


class BookingRescheduled(EventData):
    """The booking moved; ``booking_id`` is the new booking of the chain."""

    booking_id: str
    previous_booking_id: str
    tenant_id: str
    rescheduled_by: Literal["host", "guest", "agent"]
    external_ref: str | None = None


class BookingCancelled(EventData):
    booking_id: str
    tenant_id: str
    cancelled_by: Literal["host", "guest", "agent", "system"]
    reason_code: str | None = None
    late: bool = False  # less than 24 hours before the start
    external_ref: str | None = None


class BookingCompleted(EventData):
    """The meeting took place: two hours after its end with no no-show (the next pipeline step)."""

    booking_id: str
    tenant_id: str
    event_type_id: str
    external_ref: str | None = None


class BookingNoShow(EventData):
    """A no-show was marked or reverted."""

    booking_id: str
    tenant_id: str
    party: Literal["guest", "host"]
    reverted: bool = False
    external_ref: str | None = None


class SchedulingLinkExpired(EventData):
    """A one-time link ran out without a booking (follow up with the candidate)."""

    scheduling_link_id: str
    tenant_id: str
    event_type_id: str
    external_ref: str | None = None


EVENTS: dict[str, type[EventData]] = {
    "vaght.booking.created": BookingCreated,
    "vaght.booking.rescheduled": BookingRescheduled,
    "vaght.booking.cancelled": BookingCancelled,
    "vaght.booking.completed": BookingCompleted,
    "vaght.booking.no_show": BookingNoShow,
    "vaght.scheduling_link.expired": SchedulingLinkExpired,
}

# Core events this product reacts to (spec §9 "رویدادهای مصرفی"; Core v2 names)
CONSUMED = (
    "core.connection.revoked",
    "core.connection.failed",
    "core.calendar.changed",
    "core.member.removed",
    "core.user.deleted",
    "core.dsr.requested",
    "core.entitlement.changed",
    "core.message.failed",
    "core.consent.revoked",
    "core.org.closed",
    "core.product.installed",
    "core.product.uninstalled",
    "core.approval.decided",
)

ORG = "org_06H887JC6XSD1FSMZQ6DEA9HM8"
EXAMPLES: dict[str, dict[str, Any]] = {
    "vaght.booking.created": {
        "booking_id": "bkg_06H88PJEH1TXK2GK521AMEACKW",
        "tenant_id": ORG,
        "event_type_id": "evt_06H88PJE4XSHB51KGQVJD4ZGM4",
        "host_ids": ["hst_06H887GB9SV23BNM927BEMXAXG"],
        "location_kind": "custom",
        "source": "link",
        "external_ref": "kadr:app_01J9X2Y3Z4",
    },
    "vaght.booking.rescheduled": {
        "booking_id": "bkg_06H88PJEH1TXK2GK521AMEACKX",
        "previous_booking_id": "bkg_06H88PJEH1TXK2GK521AMEACKW",
        "tenant_id": ORG,
        "rescheduled_by": "guest",
        "external_ref": "kadr:app_01J9X2Y3Z4",
    },
    "vaght.booking.cancelled": {
        "booking_id": "bkg_06H88PJEH1TXK2GK521AMEACKW",
        "tenant_id": ORG,
        "cancelled_by": "host",
        "reason_code": "conflict",
        "late": False,
        "external_ref": "kadr:app_01J9X2Y3Z4",
    },
    "vaght.booking.completed": {
        "booking_id": "bkg_06H88PJEH1TXK2GK521AMEACKW",
        "tenant_id": ORG,
        "event_type_id": "evt_06H88PJE4XSHB51KGQVJD4ZGM4",
        "external_ref": "kadr:app_01J9X2Y3Z4",
    },
    "vaght.booking.no_show": {
        "booking_id": "bkg_06H88PJEH1TXK2GK521AMEACKW",
        "tenant_id": ORG,
        "party": "guest",
        "reverted": False,
        "external_ref": "kadr:app_01J9X2Y3Z4",
    },
    "vaght.scheduling_link.expired": {
        "scheduling_link_id": "lnk_06H88PJEH1TXK2GK521AMEACKW",
        "tenant_id": ORG,
        "event_type_id": "evt_06H88PJE4XSHB51KGQVJD4ZGM4",
        "external_ref": "kadr:app_01J9X2Y3Z4",
    },
}

CLOUDEVENT = "https://core.resana.ai/contracts/events/cloudevent.json"


def schema_of(event_type: str) -> dict[str, Any]:
    """The contract of one event in Core v2's convention: a JSON Schema for the whole CloudEvent,
    the envelope by reference, ``type`` pinned, ``data`` described, ``$defs`` at the root and a
    whole example (``contracts/events/<type>.json``; checked by ``resana_core.tools``)."""
    model = EVENTS[event_type]
    data = model.model_json_schema()
    defs = data.pop("$defs", {})
    schema: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://vaght.resana.ai/contracts/events/{event_type}.json",
        "title": event_type,
        "description": (model.__doc__ or "").strip(),
        "allOf": [{"$ref": CLOUDEVENT}],
        "properties": {"type": {"const": event_type}, "data": data},
        "examples": [
            {
                "specversion": "1.0",
                "id": "evt_06H88PJEH1TXK2GK521AMEACKW",
                "source": "http://vaght.localhost:3500",
                "type": event_type,
                "subject": EXAMPLES[event_type].get("booking_id")
                or EXAMPLES[event_type].get("scheduling_link_id"),
                "time": "2026-12-17T10:30:00Z",
                "datacontenttype": "application/json",
                "tenantid": ORG,
                "data": EXAMPLES[event_type],
            }
        ],
    }
    if defs:
        schema["$defs"] = defs
    return schema


def export(directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for event_type in EVENTS:
        path = directory / f"{event_type}.json"
        path.write_text(
            json.dumps(schema_of(event_type), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
        written.append(path)
    return written


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "contracts/events")
    for path in export(out):
        print(path)
