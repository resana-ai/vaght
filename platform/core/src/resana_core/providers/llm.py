"""Model access for Core.

Core no longer pins model ids. :class:`resana_core.ai.router.ModelRouter` picks a model per call
from a route (``fast``, ``smart``, ``reasoning``, ``vision``, ``long_context``, ``embed``) over the
synced OpenRouter catalog, plus any self-hosted OpenAI-compatible providers configured in
``CORE_LLM_PROVIDERS`` (OpenRouter entries there are ignored: they used to pin retired ids).
"""

import httpx

from resana_core.ai.catalog import Catalog
from resana_core.ai.router import AiUnavailableError, ModelRouter, static_models
from resana_core.ai.state import RouterState, build_state
from resana_core.settings import Settings

LlmRouter = ModelRouter
LlmUnavailableError = AiUnavailableError

__all__ = ["LlmRouter", "LlmUnavailableError", "build_router"]


def build_router(
    settings: Settings, http: httpx.AsyncClient, state: RouterState | None = None
) -> ModelRouter:
    """The router over the seed catalog; the persisted or live catalog is swapped in at start."""
    return ModelRouter(
        settings,
        http,
        state or build_state(settings.redis_url),
        Catalog.seed(settings.ai_catalog_seed),
        static=static_models(settings.llm_providers, settings.embedding_provider),
        pii_masking=settings.ai_pii_masking,
    )
