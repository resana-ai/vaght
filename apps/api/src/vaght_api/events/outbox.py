"""Emit events inside the business transaction. Payloads carry ids and status enums only."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.models.platform import OutboxEvent
from vaght_api.settings import get_settings
from vaght_common.cloudevents import dumps, make_event, topic_of

AUDIT_TOPIC = "core.audit.ingest"


def emit(
    session: AsyncSession, *, type: str, subject: str, data: dict[str, Any], tenant_id: str | None
) -> str:
    """Queue a public event (``vaght.<entity>.<verb>``); published after commit by the relay."""
    event = make_event(
        type=type,
        source=str(get_settings().public_url).rstrip("/"),
        subject=subject,
        data=data,
        tenant_id=tenant_id,
    )
    session.add(
        OutboxEvent(id=event["id"], topic=topic_of(type), key=subject, payload=dumps(event))
    )
    return str(event["id"])


def audit(
    session: AsyncSession,
    *,
    tenant_id: str | None,
    actor: str,
    action: str,
    target: str,
    agent: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append to Core's tamper-evident audit log (``core.audit.ingest``).

    ``details`` must hold no personal data.
    """
    event = make_event(
        type="core.audit.recorded",
        source=str(get_settings().public_url).rstrip("/"),
        subject=target,
        data={
            "actor": actor,
            "agent": agent,
            "action": action,
            "target": target,
            "details": details or {},
        },
        tenant_id=tenant_id,
    )
    session.add(OutboxEvent(id=event["id"], topic=AUDIT_TOPIC, key=target, payload=dumps(event)))
