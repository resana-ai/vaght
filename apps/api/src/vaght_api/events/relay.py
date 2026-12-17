"""Outbox relay: publish committed events to Kafka in order, then mark them (``python -m
vaght_api.events.relay``).
"""

import json
import signal
from collections.abc import Sequence
from typing import Protocol

import anyio
import httpx
import structlog
from sqlalchemy import func, select

from vaght_api.db import SessionMaker, create_sessionmaker, system_session
from vaght_api.errors import Problem
from vaght_api.events.outbox import AUDIT_TOPIC
from vaght_api.main import build_platform
from vaght_api.models.platform import OutboxEvent
from vaght_api.observability import EVENTS_PUBLISHED
from vaght_api.platform import Platform
from vaght_api.settings import get_settings
from vaght_common.logs import configure_logging

log = structlog.get_logger()
REFUSALS = {400, 403, 404, 413, 422}


class Producer(Protocol):
    async def send_and_wait(
        self, topic: str, value: bytes, key: bytes, headers: list[tuple[str, bytes]]
    ) -> object: ...


def set_aside(entry: OutboxEvent, action: str) -> None:
    """Never silently: the row keeps the mark that ``/metrics`` counts, and the log has an error."""
    about_deletion = any(word in action for word in ("delet", "eras", "purge", "dsr"))
    entry.refused = "deletion" if about_deletion else "entry"
    log.error("audit_entry_refused", event_id=entry.id, action=action, kind=entry.refused)


def refused(exc: Problem) -> bool:
    """Core has read this very entry and will never take it: the organisation removed the product
    or is closed, or the entry is malformed. Anything else (Core is away or busy, our own sign-in
    failed) says nothing about the entry, so it waits."""
    cause = exc.__cause__
    if isinstance(cause, httpx.HTTPStatusError):
        return "/audit" in cause.request.url.path and cause.response.status_code in REFUSALS
    return exc.status in REFUSALS


async def send_audit(platform: Platform, entries: Sequence[OutboxEvent]) -> list[OutboxEvent]:
    """The audit trail lives in Core's hash chain. Returns the entries that are dealt with: taken by
    Core, or refused for good and logged. The first one that finds Core away ends the round."""
    done: list[OutboxEvent] = []
    for entry in entries:
        event = json.loads(entry.payload)
        data = event.get("data") or {}
        tenant = event.get("tenantid")
        try:
            await platform.audit(
                # a person's own space and the public library have no organisation in Core
                org_id=tenant if isinstance(tenant, str) and tenant.startswith("org_") else None,
                actor={"user_id": data.get("actor"), "agent": data.get("agent")},
                action=str(data.get("action")),
                subject=str(data.get("target") or event.get("subject") or ""),
                meta=data.get("details") or {},
                idempotency_key=entry.id,
            )
        except Problem as exc:
            if not refused(exc):
                break
            set_aside(entry, str(data.get("action")))
        done.append(entry)
    return done


async def relay_once(
    sessionmaker: SessionMaker,
    producer: Producer,
    batch: int = 200,
    platform: Platform | None = None,
) -> int:
    """Publish due events, and hand due audit entries to Core. Each has its own transaction: while
    Core is away the entries wait in the outbox and the events of everybody still go out."""
    async with system_session(sessionmaker) as session:
        rows = (
            await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None), OutboxEvent.topic != AUDIT_TOPIC)
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
                .limit(batch)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for event in rows:
            await producer.send_and_wait(
                event.topic,
                value=event.payload,
                key=event.key.encode(),
                headers=[("content-type", b"application/cloudevents+json")],
            )
            event.published_at = func.now()
            EVENTS_PUBLISHED.labels(event.topic).inc()
    if platform is None:
        return len(rows)
    async with system_session(sessionmaker) as session:
        entries = (
            await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None), OutboxEvent.topic == AUDIT_TOPIC)
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
                .limit(batch)
                .with_for_update(skip_locked=True)
            )
        ).all()
        done = await send_audit(platform, entries)
        for entry in done:
            entry.published_at = func.now()
            EVENTS_PUBLISHED.labels(entry.topic).inc()
    return len(rows) + len(done)


async def main() -> None:  # pragma: no cover - exercised against Kafka in the compose e2e stack
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.kafka_bootstrap is None:
        log.warning("relay_disabled", reason="VAGHT_KAFKA_BOOTSTRAP is not set")
        return
    from aiokafka import AIOKafkaProducer

    engine, sessionmaker = create_sessionmaker(str(settings.database_url))
    kafka = AIOKafkaProducer(
        bootstrap_servers=settings.kafka_bootstrap, enable_idempotence=True, acks="all"
    )
    platform = build_platform(settings)
    stop = anyio.Event()
    await kafka.start()
    try:
        async with anyio.create_task_group() as tg:

            async def watch_signals() -> None:
                with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                    async for _ in signals:
                        stop.set()
                        return

            tg.start_soon(watch_signals)
            while not stop.is_set():
                sent = await relay_once(sessionmaker, kafka, platform=platform)
                if sent == 0:
                    with anyio.move_on_after(0.5):
                        await stop.wait()
            tg.cancel_scope.cancel()
    finally:
        await kafka.stop()
        await platform.aclose()
        await engine.dispose()


if __name__ == "__main__":
    anyio.run(main)
