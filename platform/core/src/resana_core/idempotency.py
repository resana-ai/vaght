"""Keys that name one thing: a message, an agent run, an approval.

A caller retries with the same key, and the same key must mean the same request. Core keeps a
SHA-256 of what a key names next to it (:func:`fingerprint`), so a key reused for something else
is refused with ``422 idempotency_key_reused``, as draft-ietf-httpapi-idempotency-key-header
asks, and never answered with the first thing. Uses of one key are serialised (:func:`hold`): a
second request with it waits for the first one's transaction, then finds what it made.
"""

import hashlib
import json
from datetime import date, datetime
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.errors import ProblemError

log = structlog.get_logger(__name__)


class KeyReusedError(ProblemError):
    """An idempotency key already names something else."""

    def __init__(self, what: str = "request") -> None:
        super().__init__(
            422,
            "idempotency_key_reused",
            f"this Idempotency-Key was used for a different {what}; use a new key",
        )


def _plain(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, set | frozenset):
        return sorted(value)
    raise TypeError(f"{type(value).__name__} has no canonical form")


def fingerprint(**parts: Any) -> str:
    """SHA-256 of ``parts`` as canonical JSON (sorted keys, no spacing)."""
    canonical = json.dumps(
        parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_plain
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def hold(session: AsyncSession, scope: str, key: str) -> None:
    """Hold ``key`` until this transaction ends; another use of it waits until then."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"{scope}:{key}"}
    )


def same(stored: str | None, digest: str, *, what: str, key: str, **context: Any) -> None:
    """Refuse a key whose stored fingerprint is not ``digest`` (rows from before fingerprints
    were kept have none and are taken as they are). Logged as an error: inside Core a reused key
    is a bug, not a client's mistake."""
    if stored is not None and stored != digest:
        log.error("idempotency.key_reused", what=what, key=key, **context)
        raise KeyReusedError(what)
