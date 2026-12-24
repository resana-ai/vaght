"""Embeddings for Core's own features (talent search, requirement matching), through the AI
layer's gateway so they are routed, budgeted and logged like every other model call. When no
embedding model is configured or the call fails, callers fall back to lexical matching."""

import structlog

from resana_core.errors import ProblemError
from resana_core.providers.embeddings import EmbeddingUnavailableError
from resana_core.runtime import Runtime

log = structlog.get_logger(__name__)


async def embed(
    rt: Runtime, texts: list[str], *, product: str, org_id: str | None = None
) -> tuple[str, list[list[float]]] | None:
    if not texts or not rt.llm.embeddings_configured:
        return None
    try:
        model, vectors, _ = await rt.ai.gateway.embed(texts, product=product, org_id=org_id)
    except (EmbeddingUnavailableError, ProblemError) as exc:
        log.warning("semantic.embeddings_unavailable", error=str(exc)[:200])
        return None
    return model, vectors
