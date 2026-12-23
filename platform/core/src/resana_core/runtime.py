import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from resana_core.db import create_engine, create_sessionmaker
from resana_core.keys import KeyRing
from resana_core.kit.bus import InMemoryBus, KafkaPublisher, Publisher, ensure_topics
from resana_core.kit.events import CORE_EVENT_TOPICS, DEAD_LETTER_TOPIC
from resana_core.providers.mail import SmtpMailer
from resana_core.providers.payments import Zarinpal
from resana_core.providers.scanner import ClamdScanner
from resana_core.providers.sms import SmsSender, build_sms
from resana_core.providers.storage import S3Storage, Storage, build_storage
from resana_core.ratelimit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from resana_core.settings import Settings

if TYPE_CHECKING:
    from resana_core.ai.layer import AiLayer
    from resana_core.ai.router import ModelRouter
    from resana_core.registry import Registry

REGISTRY_TTL_SECONDS = 30.0


@dataclass
class Runtime:
    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    http: httpx.AsyncClient
    keys: KeyRing
    storage: Storage
    mailer: SmtpMailer
    limiter: RateLimiter
    publisher: Publisher
    ai: AiLayer  # model router, AI gateway, agents, MCP gateway, sandboxes (resana_core.ai)
    scanner: ClamdScanner | None = None
    sms: SmsSender | None = None
    payments: Zarinpal | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    notify: asyncio.Event = field(default_factory=asyncio.Event)
    _registry: Registry | None = field(default=None, repr=False)
    _registry_loaded: float = 0.0

    async def registry(self) -> Registry:
        """Products, their events, MCP endpoints and tool classes; cached for a few seconds."""
        from resana_core.registry import Registry

        if (
            self._registry is None
            or time.monotonic() - self._registry_loaded > REGISTRY_TTL_SECONDS
        ):
            async with self.sessionmaker() as session:
                self._registry = await Registry.load(session)
            self._registry_loaded = time.monotonic()
        return self._registry

    def invalidate_registry(self) -> None:
        self._registry = None

    @property
    def llm(self) -> ModelRouter:
        return self.ai.router

    @classmethod
    def build(
        cls,
        settings: Settings,
        *,
        publisher: Publisher | None = None,
        http: httpx.AsyncClient | None = None,
    ) -> Runtime:
        from resana_core.ai.layer import AiLayer

        engine = create_engine(
            settings.database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
        )
        sessionmaker = create_sessionmaker(engine)
        client = http or httpx.AsyncClient(
            timeout=30, headers={"User-Agent": "resana-core/2"}, follow_redirects=False
        )
        limiter: RateLimiter = (
            RedisRateLimiter(settings.redis_url) if settings.redis_url else MemoryRateLimiter()
        )
        bus: Publisher
        if publisher is not None:
            bus = publisher
        elif settings.kafka_bootstrap:
            bus = KafkaPublisher(settings.kafka_bootstrap, "resana-core")
        else:
            bus = InMemoryBus()
        mailer = SmtpMailer(settings)
        rt = cls(
            settings=settings,
            engine=engine,
            sessionmaker=sessionmaker,
            http=client,
            keys=KeyRing(sessionmaker, settings.issuer),
            storage=build_storage(settings),
            mailer=mailer,
            limiter=limiter,
            publisher=bus,
            ai=AiLayer(settings, client, sessionmaker),
            scanner=ClamdScanner(settings.clamd_host, settings.clamd_port)
            if settings.clamd_host
            else None,
            sms=build_sms(settings, client, mailer),
            payments=Zarinpal(
                client,
                settings.zarinpal_merchant_id.get_secret_value(),
                sandbox=settings.zarinpal_sandbox,
            )
            if settings.zarinpal_merchant_id
            else None,
        )
        rt.ai.bind(rt)
        return rt

    async def start(self) -> None:
        if isinstance(self.storage, S3Storage):
            await self.storage.ensure_bucket()
        if isinstance(self.publisher, KafkaPublisher) and self.settings.kafka_bootstrap:
            await ensure_topics(
                self.settings.kafka_bootstrap, (*CORE_EVENT_TOPICS, DEAD_LETTER_TOPIC)
            )
            await self.publisher.start()
        await self.keys.ensure()
        await self.ai.start()

    async def stop(self) -> None:
        if isinstance(self.publisher, KafkaPublisher):
            await self.publisher.stop()
        if isinstance(self.limiter, RedisRateLimiter):
            await self.limiter.close()
        await self.ai.close()
        await self.http.aclose()
        await self.engine.dispose()
