import asyncio
import contextlib
import signal
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

import structlog
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError

from resana_core.kit.events import DEAD_LETTER_TOPIC, CloudEvent

log = structlog.get_logger(__name__)

Handler = Callable[[str, CloudEvent], Awaitable[None]]


class Publisher(Protocol):
    async def publish(self, topic: str, key: str, payload: bytes) -> None: ...


class KafkaPublisher:
    def __init__(self, bootstrap: str, client_id: str) -> None:
        self._producer = AIOKafkaProducer(
            bootstrap_servers=bootstrap,
            client_id=client_id,
            acks="all",
            enable_idempotence=True,
            linger_ms=5,
        )

    async def start(self) -> None:
        await self._producer.start()

    async def stop(self) -> None:
        await self._producer.stop()

    async def publish(self, topic: str, key: str, payload: bytes) -> None:
        await self._producer.send_and_wait(
            topic,
            key=key.encode(),
            value=payload,
            headers=[("content-type", b"application/cloudevents+json")],
        )


@dataclass
class InMemoryBus:
    messages: dict[str, list[tuple[str, bytes]]] = field(default_factory=lambda: defaultdict(list))
    handlers: dict[str, list[Handler]] = field(default_factory=lambda: defaultdict(list))
    history: dict[str, list[bytes]] = field(default_factory=lambda: defaultdict(list))

    async def publish(self, topic: str, key: str, payload: bytes) -> None:
        self.messages[topic].append((key, payload))
        self.history[topic].append(payload)

    def subscribe(self, topics: Iterable[str], handler: Handler) -> None:
        for topic in topics:
            self.handlers[topic].append(handler)

    def events(self, topic: str) -> list[CloudEvent]:
        return [CloudEvent.from_bytes(p) for p in self.history[topic]]

    async def drain(self) -> int:
        delivered = 0
        while any(self.messages.values()):
            for topic in list(self.messages):
                pending, self.messages[topic] = self.messages[topic], []
                for _, payload in pending:
                    for handler in self.handlers.get(topic, []):
                        await handler(topic, CloudEvent.from_bytes(payload))
                        delivered += 1
        return delivered


async def ensure_topics(
    bootstrap: str, topics: Iterable[str], partitions: int = 3, replication: int = 1
) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap)
    await admin.start()
    try:
        existing = set(await admin.list_topics())
        wanted = [
            NewTopic(t, num_partitions=partitions, replication_factor=replication)
            for t in topics
            if t not in existing
        ]
        if wanted:
            with contextlib.suppress(TopicAlreadyExistsError):
                await admin.create_topics(wanted)
    finally:
        await admin.close()


class Consumer:
    def __init__(
        self,
        *,
        bootstrap: str,
        group_id: str,
        topics: list[str],
        handler: Handler,
        dlq: Publisher | None = None,
        max_attempts: int = 5,
    ) -> None:
        self._consumer = AIOKafkaConsumer(
            *topics,
            bootstrap_servers=bootstrap,
            group_id=group_id,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            client_id=group_id,
        )
        self._handler = handler
        self._dlq = dlq
        self._max_attempts = max_attempts
        self._group = group_id
        self._stopping = asyncio.Event()

    def stop(self) -> None:
        self._stopping.set()

    async def run(self) -> None:
        await self._consumer.start()
        log.info("consumer.started", group=self._group)
        try:
            while not self._stopping.is_set():
                batches = await self._consumer.getmany(timeout_ms=500, max_records=100)
                for tp, records in batches.items():
                    for record in records:
                        await self._dispatch(tp.topic, record.value or b"", record.key)
                    # getmany advances all fetched partitions before any handler runs.
                    if records:
                        await self._consumer.commit({tp: records[-1].offset + 1})
        finally:
            await self._consumer.stop()
            log.info("consumer.stopped", group=self._group)

    async def _dispatch(self, topic: str, payload: bytes, key: bytes | None) -> None:
        try:
            event = CloudEvent.from_bytes(payload)
        except ValueError:
            log.warning("consumer.malformed", topic=topic)
            await self._dead_letter(topic, key, payload)
            return
        for attempt in range(1, self._max_attempts + 1):
            try:
                await self._handler(topic, event)
            except Exception:
                log.exception(
                    "consumer.handler_failed",
                    topic=topic,
                    event_id=event.id,
                    type=event.type,
                    attempt=attempt,
                )
                if attempt < self._max_attempts:
                    await asyncio.sleep(min(0.2 * 2**attempt, 5))
            else:
                return
        await self._dead_letter(topic, key, payload)

    async def _dead_letter(self, topic: str, key: bytes | None, payload: bytes) -> None:
        if self._dlq is not None:
            await self._dlq.publish(DEAD_LETTER_TOPIC, (key or b"").decode() or topic, payload)


def install_signal_handlers(stop: Callable[[], None]) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop)
