"""CloudEvents 1.0 helpers shared by Core and the products that vendor it.

Core publishes its own ``core.*`` events through the outbox. Product event types are not known
here: each product declares the types it publishes in its manifest, and :func:`product_event`
checks an event against that declaration (see :mod:`resana_core.registry`).
"""

import json
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field

from resana_core.kit.ids import new_id

SPEC_VERSION: Final = "1.0"

DEAD_LETTER_TOPIC: Final = "core.dlq"

CORE_EVENT_TOPICS: Final = (
    "core.agent",
    "core.ai",
    "core.application",
    "core.approval",
    "core.calendar",
    "core.company",
    "core.connection",
    "core.consent",
    "core.contact",
    "core.document",
    "core.dsr",
    "core.entitlement",
    "core.file",
    "core.handoff",
    "core.hire",
    "core.invoice",
    "core.job",
    "core.member",
    "core.message",
    "core.messenger",
    "core.org",
    "core.product",
    "core.profile",
    "core.reference",
    "core.sequence",
    "core.subscription",
    "core.user",
)

FORBIDDEN_DATA_KEYS: Final = frozenset(
    {
        "name",
        "full_name",
        "first_name",
        "last_name",
        "email",
        "phone",
        "mobile",
        "address",
        "answers",
        "resume",
        "resume_text",
        "body",
        "note",
        "score",
        "match_score",
        "band",
        "compensation",
        "salary_offer",
        "amount_offered",
        "rating",
        "evidence",
    }
)


class CloudEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    specversion: str = SPEC_VERSION
    id: str = Field(default_factory=lambda: new_id("evt"))
    source: str
    type: str
    subject: str | None = None
    time: datetime = Field(default_factory=lambda: datetime.now(UTC))
    datacontenttype: str = "application/json"
    tenantid: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)

    def to_bytes(self) -> bytes:
        return self.model_dump_json(exclude_none=True).encode()

    @classmethod
    def from_bytes(cls, raw: bytes) -> CloudEvent:
        return cls.model_validate(json.loads(raw))


class PersonalDataInEventError(ValueError):
    pass


class EventContractError(ValueError):
    pass


def topic_for(event_type: str) -> str:
    """``kadr.job.published`` and ``core.job.closed`` go to ``kadr.job`` and ``core.job``."""
    parts = event_type.split(".")
    if len(parts) < 3 or not all(parts):
        raise EventContractError(
            f"event type {event_type!r} must look like <product>.<noun>.<verb>"
        )
    return ".".join(parts[:2])


def assert_no_personal_data(data: dict[str, Any]) -> None:
    def walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, inner in value.items():
                if key in FORBIDDEN_DATA_KEYS:
                    raise PersonalDataInEventError(f"personal field {path}{key} in event data")
                walk(inner, f"{path}{key}.")
        elif isinstance(value, list):
            for item in value:
                walk(item, path)

    walk(data, "")


def product_event(
    event_type: str,
    *,
    source: str,
    tenant_id: str | None,
    key: str,
    data: dict[str, Any],
    declared: Collection[str],
    allow_personal_data: Collection[str] = (),
) -> tuple[str, str, CloudEvent]:
    """Build a product's public event and return ``(topic, key, event)``.

    ``declared`` is the list of event types the product's manifest publishes; anything else is a
    contract error. Event data must not carry personal fields unless the type is listed in
    ``allow_personal_data`` (for example a job advert, which is public by design).
    """
    if event_type not in declared:
        raise EventContractError(f"{event_type} is not declared in the product manifest")
    if event_type not in allow_personal_data:
        assert_no_personal_data(data)
    topic = topic_for(event_type)
    event = CloudEvent(source=source, type=event_type, subject=key, tenantid=tenant_id, data=data)
    return topic, key, event
