import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.models import AuditEvent

GENESIS = "0" * 64


def _digest(prev: str, entry: dict[str, Any]) -> str:
    canonical = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{prev}|{canonical}".encode()).hexdigest()


def _entry(event: AuditEvent) -> dict[str, Any]:
    return {
        "org_id": event.org_id,
        "product": event.product,
        "actor": event.actor,
        "action": event.action,
        "subject": event.subject,
        "meta": event.meta,
        "at": event.at.astimezone(UTC).isoformat(),
    }


async def record(
    session: AsyncSession,
    *,
    org_id: str | None,
    product: str,
    actor: dict[str, Any],
    action: str,
    subject: str | None = None,
    meta: dict[str, Any] | None = None,
) -> AuditEvent:
    chain = org_id or "core"
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:chain))"), {"chain": f"audit:{chain}"}
    )
    prev = await session.scalar(
        select(AuditEvent.hash)
        .where(AuditEvent.org_id == org_id if org_id is not None else AuditEvent.org_id.is_(None))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    event = AuditEvent(
        org_id=org_id,
        product=product,
        actor=actor,
        action=action,
        subject=subject,
        meta=meta or {},
        at=datetime.now(UTC).replace(microsecond=0),
        prev_hash=prev or GENESIS,
        hash="",
    )
    event.hash = _digest(event.prev_hash, _entry(event))
    session.add(event)
    await session.flush()
    return event


async def verify_chain(session: AsyncSession, org_id: str | None) -> tuple[bool, int]:
    rows = (
        await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.org_id == org_id if org_id is not None else AuditEvent.org_id.is_(None)
            )
            .order_by(AuditEvent.id)
        )
    ).all()
    prev = GENESIS
    for index, row in enumerate(rows):
        if row.prev_hash != prev or row.hash != _digest(prev, _entry(row)):
            return False, index
        prev = row.hash
    return True, len(rows)
