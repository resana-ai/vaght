import asyncio
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from resana_core.kit.bus import Publisher
from resana_core.kit.events import CloudEvent, topic_for
from resana_core.models import OutboxEvent

log = structlog.get_logger(__name__)

SOURCE = "resana/core"


async def emit(
    session: AsyncSession,
    event_type: str,
    *,
    key: str,
    data: dict[str, Any],
    org_id: str | None = None,
) -> CloudEvent:
    event = CloudEvent(source=SOURCE, type=event_type, subject=key, tenantid=org_id, data=data)
    session.add(
        OutboxEvent(
            topic=topic_for(event_type),
            key=key,
            payload=event.model_dump(mode="json", exclude_none=True),
            created_at=datetime.now(UTC),
        )
    )
    return event


async def relay_once(
    sessionmaker: async_sessionmaker[AsyncSession], publisher: Publisher, *, batch: int = 200
) -> int:
    async with sessionmaker() as session, session.begin():
        rows = (
            await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.id)
                .limit(batch)
                .with_for_update(skip_locked=True)
            )
        ).all()
        published: list[int] = []
        for row in rows:
            try:
                await publisher.publish(
                    row.topic, row.key, CloudEvent.model_validate(row.payload).to_bytes()
                )
            except Exception:
                log.exception("outbox.publish_failed", topic=row.topic, outbox_id=row.id)
                row.attempts += 1
                break
            published.append(row.id)
        if published:
            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id.in_(published))
                .values(published_at=datetime.now(UTC))
            )
        return len(published)


async def relay_forever(
    sessionmaker: async_sessionmaker[AsyncSession],
    publisher: Publisher,
    stop: asyncio.Event,
    *,
    interval: float = 0.5,
) -> None:
    while not stop.is_set():
        try:
            moved = await relay_once(sessionmaker, publisher)
        except Exception:
            log.exception("outbox.relay_failed")
            moved = 0
        if moved == 0:
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                continue
