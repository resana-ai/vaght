"""Vector helpers. Embedding calls go through the model router (``resana_core.ai.router``):
``POST /platform/v1/ai/embeddings`` and :meth:`resana_core.ai.gateway.AiGateway.embed`."""

import math

from resana_core.ai.router import AiUnavailableError as EmbeddingUnavailableError

__all__ = ["EmbeddingUnavailableError", "cosine"]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
