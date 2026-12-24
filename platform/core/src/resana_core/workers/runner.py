import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg
import structlog
import uvicorn
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import select
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from resana_core import outbox
from resana_core.kit.bus import (
    Consumer,
    InMemoryBus,
    KafkaPublisher,
    ensure_topics,
    install_signal_handlers,
)
from resana_core.models import Product
from resana_core.runtime import Runtime
from resana_core.services import bot_updates, comms, files, webhooks
from resana_core.workers import events, inbound

log = structlog.get_logger(__name__)


async def repeat(
    name: str,
    fn: Callable[[], Awaitable[int]],
    stop: asyncio.Event,
    wake: asyncio.Event | None,
    idle: float,
) -> None:
    """Run ``fn`` until ``stop``: again at once while it reports work, else after ``wake`` or
    ``idle`` seconds."""
    while not stop.is_set():
        try:
            moved = await fn()
        except Exception:
            log.exception("core.loop_failed", loop=name)
            moved = 0
        if moved:
            continue
        waiter = wake if wake is not None else stop
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(waiter.wait(), timeout=idle)
        if wake is not None:
            wake.clear()


async def _listen(rt: Runtime, channels: dict[str, asyncio.Event], stop: asyncio.Event) -> None:
    dsn = rt.settings.session_dsn
    while not stop.is_set():
        try:
            connection = await asyncpg.connect(dsn)
        except OSError, asyncpg.PostgresError:
            log.warning("core.listen_unavailable")
            await asyncio.sleep(5)
            continue
        try:
            for channel, event in channels.items():
                await connection.add_listener(channel, lambda *_args, e=event: e.set())
            await stop.wait()
        finally:
            with contextlib.suppress(Exception):
                await connection.close()


async def product_topics(rt: Runtime) -> list[str]:
    async with rt.sessionmaker() as session:
        topics: set[str] = set()
        for product in (await session.scalars(select(Product))).all():
            topics.update(product.event_topics)
    return sorted(topics)


def health(state: dict[str, Any]) -> Starlette:
    async def livez(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def readyz(_: Request) -> Response:
        ready = bool(state.get("ready"))
        return JSONResponse(
            {"status": "ok" if ready else "starting", **state.get("info", {})},
            status_code=200 if ready else 503,
        )

    async def metrics(_: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return Starlette(
        routes=[Route("/livez", livez), Route("/readyz", readyz), Route("/metrics", metrics)]
    )


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        return None


async def run(rt: Runtime, *, port: int, inbound_smtp: bool = True) -> None:
    stop = asyncio.Event()
    install_signal_handlers(stop.set)
    state: dict[str, Any] = {"ready": False, "info": {}}
    server = _Server(uvicorn.Config(health(state), host="0.0.0.0", port=port, log_level="warning"))
    server_task = asyncio.create_task(server.serve())
    tasks: list[asyncio.Task[Any]] = []
    consumer: Consumer | None = None
    try:
        await rt.start()
        message_wake, webhook_wake, messenger_wake = (
            asyncio.Event(),
            asyncio.Event(),
            asyncio.Event(),
        )
        channels = {
            "platform_messages": message_wake,
            "platform_webhooks": webhook_wake,
            "platform_messenger": messenger_wake,
        }
        tasks.append(asyncio.create_task(_listen(rt, channels, stop)))
        tasks.append(asyncio.create_task(outbox.relay_forever(rt.sessionmaker, rt.publisher, stop)))
        tasks.append(
            asyncio.create_task(
                repeat("messages", lambda: comms.dispatch_due(rt), stop, message_wake, 3)
            )
        )
        tasks.append(
            asyncio.create_task(
                repeat("webhooks", lambda: webhooks.dispatch_due(rt), stop, webhook_wake, 5)
            )
        )
        tasks.append(
            asyncio.create_task(
                repeat("messenger", lambda: bot_updates.dispatch_due(rt), stop, messenger_wake, 5)
            )
        )
        tasks.append(
            asyncio.create_task(repeat("scans", lambda: files.scan_queued(rt), stop, None, 15))
        )

        if inbound_smtp:
            tasks.append(asyncio.create_task(inbound.serve(rt, stop)))
        topics = await product_topics(rt)
        if topics and rt.settings.kafka_bootstrap:
            await ensure_topics(
                rt.settings.kafka_bootstrap,
                topics,
                partitions=rt.settings.kafka_topic_partitions,
                replication=rt.settings.kafka_replication_factor,
            )
            consumer = Consumer(
                bootstrap=rt.settings.kafka_bootstrap,
                group_id="resana-core",
                topics=topics,
                handler=lambda topic, event: events.handle(rt, topic, event),
                dlq=rt.publisher if isinstance(rt.publisher, KafkaPublisher) else None,
            )
            tasks.append(asyncio.create_task(consumer.run()))
        elif isinstance(rt.publisher, InMemoryBus):
            rt.publisher.subscribe(topics, lambda topic, event: events.handle(rt, topic, event))
        state["ready"] = True
        state["info"] = {"topics": topics, "inbound_smtp": inbound_smtp}
        log.info("core.worker_started", topics=topics)
        await stop.wait()
    finally:
        state["ready"] = False
        if consumer is not None:
            consumer.stop()
        stop.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await rt.stop()
        server.should_exit = True
        await server_task
