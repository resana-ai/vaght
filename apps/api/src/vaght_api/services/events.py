"""Publish ``vaght.*`` events through the outbox (validated against the catalog) and audit records.

Partition key = the entity the event is about (``booking_id``, ``scheduling_link_id``), so a
consumer sees one booking's events in order.
"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.events.catalog import EVENTS
from vaght_api.events.outbox import audit as outbox_audit
from vaght_api.events.outbox import emit
from vaght_api.security import Principal

_SUBJECT = {"vaght.scheduling_link.expired": "scheduling_link_id"}


def publish(session: AsyncSession, event_type: str, *, tenant_id: str, **data: Any) -> str:
    schema = EVENTS[event_type]
    if "tenant_id" in schema.model_fields:
        data = {**data, "tenant_id": tenant_id}
    model = schema.model_validate(data)
    subject = str(data[_SUBJECT.get(event_type, "booking_id")])
    return emit(
        session,
        type=event_type,
        subject=subject,
        data=model.model_dump(mode="json"),
        tenant_id=tenant_id,
    )


def audit(
    session: AsyncSession,
    principal: Principal | None,
    *,
    tenant_id: str | None,
    action: str,
    target: str,
    details: dict[str, Any] | None = None,
    actor: str | None = None,
) -> None:
    """Core ``audit``: who did what to which id. ``details`` holds ids and enums only."""
    outbox_audit(
        session,
        tenant_id=tenant_id,
        actor=actor or (f"user:{principal.sub}" if principal else "system:vaght"),
        action=f"vaght.{action}",
        target=target,
        agent=principal.agent if principal else None,
        details=details,
    )
