"""The AI layer of one Core process: the model router and the budget/metering gateway around it.

``Runtime.build`` creates it and binds it to the finished runtime.
"""

import asyncio
from typing import TYPE_CHECKING, Any

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from resana_core.ai import catalog as catalog_mod
from resana_core.ai import tracing
from resana_core.ai.gateway import AiGateway
from resana_core.ai.router import ModelRouter
from resana_core.ai.state import RouterState, build_state
from resana_core.providers.llm import build_router
from resana_core.settings import Settings

if TYPE_CHECKING:
    from resana_core.agents.definitions import Definitions
    from resana_core.agents.notify import RunNotifier
    from resana_core.mcp.gateway import Gateway
    from resana_core.runtime import Runtime
    from resana_core.sandbox.service import Sandboxes

log = structlog.get_logger(__name__)

CATALOG_LOCK = 0x5245_5341_4941  # pg advisory lock id: one catalog sync at a time


class AiLayer:
    def __init__(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        sessionmaker: async_sessionmaker[AsyncSession],
        state: RouterState | None = None,
    ) -> None:
        self.settings = settings
        self.http = http
        self.sessionmaker = sessionmaker
        self.state = state or build_state(settings.redis_url)
        self.router: ModelRouter = build_router(settings, http, self.state)
        self.gateway = AiGateway(self.router, sessionmaker, settings)
        self._rt: Runtime | None = None
        self._definitions: Definitions | None = None
        self._notifier: RunNotifier | None = None
        self._tools: Gateway | None = None
        self._sandboxes: Sandboxes | None = None

    def bind(self, rt: Runtime) -> None:
        self._rt = rt

    @property
    def rt(self) -> Runtime:
        if self._rt is None:
            raise RuntimeError("the AI layer is not bound to a runtime")
        return self._rt

    @property
    def definitions(self) -> Definitions:
        if self._definitions is None:
            from resana_core.agents.definitions import Definitions

            self._definitions = Definitions(self.settings.agents_definitions_dir)
        return self._definitions

    @property
    def tools(self) -> Gateway:
        """The MCP tool gateway (Core's tools and every product's) used by /mcp and the runtime."""
        if self._tools is None:
            from resana_core.mcp.gateway import Gateway

            self._tools = Gateway(self.rt)
        return self._tools

    @property
    def sandboxes(self) -> Sandboxes:
        """Sandboxes on the configured provider (``CORE_SANDBOX_PROVIDER``)."""
        if self._sandboxes is None:
            from resana_core.sandbox.service import Sandboxes, build_provider

            self._sandboxes = Sandboxes(
                self.settings, self.sessionmaker, build_provider(self.settings)
            )
        return self._sandboxes

    @property
    def notifier(self) -> RunNotifier:
        if self._notifier is None:
            from resana_core.agents.notify import RunNotifier

            self._notifier = RunNotifier(self.settings.database_url)
        return self._notifier

    async def start(self, service: str = "resana-core") -> None:
        """Route on the persisted catalog when one exists (every replica sees the same models)."""
        tracing.configure(service, self.settings.otel_endpoint)
        try:
            async with self.sessionmaker() as session:
                stored = await catalog_mod.load(session)
        except Exception as exc:  # the table may not exist before the first migration
            log.warning("ai.catalog_load_failed", error=str(exc)[:200])
            stored = catalog_mod.Catalog()
        if len(stored):
            self.router.swap_catalog(stored)
        else:
            self.router.swap_catalog(self.router.catalog)

    async def refresh_catalog(self, *, force: bool = False) -> int | None:
        """Sync the OpenRouter catalog if it is stale. The rows are written under a transaction
        advisory lock, so replicas never write them at the same time."""
        current = self.router.catalog
        age = current.age_hours()
        if not force and age is not None and age < self.settings.ai_catalog_refresh_hours:
            return None
        fresh = await catalog_mod.sync(
            self.sessionmaker, self.http, self.settings.ai_openrouter_base_url, lock=CATALOG_LOCK
        )
        self.router.swap_catalog(fresh)
        return len(fresh)

    async def catalog_loop(self, stop: asyncio.Event) -> None:
        """Refresh the catalog while it is stale; ``CORE_AI_CATALOG_REFRESH_HOURS=0`` keeps the
        persisted (or seed) catalog as it is, for offline installs."""
        if self.settings.ai_catalog_refresh_hours <= 0:
            return
        interval = max(300.0, self.settings.ai_catalog_refresh_hours * 3600 / 6)
        while not stop.is_set():
            try:
                await self.refresh_catalog()
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("ai.catalog_sync_failed", error=str(exc)[:300])
            except Exception:
                log.exception("ai.catalog_sync_crashed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                continue

    def capabilities(self) -> dict[str, Any]:
        return {
            "ai": self.router.configured,
            "embeddings": self.router.embeddings_configured,
            "routes": sorted(self.router.route_specs),
            "sandboxes": self.settings.sandbox_provider != "disabled",
        }

    async def close(self) -> None:
        if self._sandboxes is not None:
            await self._sandboxes.close()
        if self._notifier is not None:
            await self._notifier.close()
        await self.state.close()
