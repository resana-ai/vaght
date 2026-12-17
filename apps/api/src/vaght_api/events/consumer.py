"""Idempotent consumption of Core and partner events (``python -m vaght_api.events.consumer``).

Each CloudEvent id is recorded in ``processed_events`` in the same transaction as its effect, so a
redelivered event is a no-op. Handlers live in :mod:`vaght_api.events.handlers`.
"""

import signal
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.db import SessionMaker, create_sessionmaker, system_session
from vaght_api.models.platform import ProcessedEvent
from vaght_api.platform import Platform
from vaght_api.settings import get_settings
from vaght_common.cloudevents import loads
from vaght_common.logs import configure_logging

log = structlog.get_logger()

CONSUMER = "vaght-api"

type Handler = Callable[[AsyncSession, Platform, dict[str, Any]], Awaitable[None]]


async def handle(
    sessionmaker: SessionMaker, platform: Platform, handlers: dict[str, Handler], raw: bytes
) -> bool:
    """Process one event; returns False if it was a duplicate or has no handler."""
    event = loads(raw)
    handler = handlers.get(event["type"])
    if handler is None:
        return False
    async with system_session(sessionmaker) as session:
        inserted = await session.execute(
            insert(ProcessedEvent)
            .values(id=event["id"], consumer=CONSUMER)
            .on_conflict_do_nothing()
            .returning(ProcessedEvent.id)
        )
        if inserted.scalar_one_or_none() is None:
            return False
        await handler(session, platform, event)
    log.info("event_processed", type=event["type"], event_id=event["id"])
    return True


async def main() -> None:  # pragma: no cover - exercised against Kafka in the compose e2e stack
    from aiokafka import AIOKafkaConsumer

    from vaght_api.events.handlers import HANDLERS, TOPICS
    from vaght_api.main import build_platform

    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.kafka_bootstrap is None:
        log.warning("consumer_disabled", reason="VAGHT_KAFKA_BOOTSTRAP is not set")
        return
    engine, sessionmaker = create_sessionmaker(str(settings.database_url))
    platform = build_platform(settings)
    consumer = AIOKafkaConsumer(
        *TOPICS,
        bootstrap_servers=settings.kafka_bootstrap,
        group_id=CONSUMER,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    stop = anyio.Event()
    try:
        async with anyio.create_task_group() as tg:

            async def watch_signals() -> None:
                with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                    async for _ in signals:
                        stop.set()
                        return

            tg.start_soon(watch_signals)
            while not stop.is_set():
                batch = await consumer.getmany(timeout_ms=500, max_records=100)
                for records in batch.values():
                    for record in records:
                        await handle(sessionmaker, platform, HANDLERS, record.value)
                if batch:
                    await consumer.commit()
            tg.cancel_scope.cancel()
    finally:
        await consumer.stop()
        await platform.aclose()
        await engine.dispose()


if __name__ == "__main__":
    anyio.run(main)
