"""``Idempotency-Key`` on effectful POSTs (README §7, handbook §6.5).

The key is scoped to the caller (org + subject), kept 24 h with a hash of the request body:
the same request returns the stored response; the same key with a different body is ``422
idempotency-key-reused``; a concurrent duplicate gets ``409 idempotency-in-progress``.
Valkey in staging/prod, an in-memory store for local runs and tests.
"""

import hashlib
import json
import time
from collections.abc import Callable, Coroutine
from typing import Any, Protocol

from fastapi import Request, Response
from fastapi.routing import APIRoute
from redis.asyncio import Redis

from vaght_api.domain.meetings import PRIVATE_LOCATIONS
from vaght_api.errors import Problem, problem_response

TTL_SECONDS = 24 * 3600
_PENDING = "__pending__"


class IdempotencyStore(Protocol):
    async def reserve(self, key: str, fingerprint: str) -> dict[str, Any] | None: ...
    async def complete(self, key: str, record: dict[str, Any], ttl: int = TTL_SECONDS) -> None: ...
    async def release(self, key: str) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, dict[str, Any]]] = {}

    async def reserve(self, key: str, fingerprint: str) -> dict[str, Any] | None:
        now = time.monotonic()
        current = self._data.get(key)
        if current and current[0] > now:
            return current[1]
        self._data[key] = (now + TTL_SECONDS, {"fingerprint": fingerprint, "status": _PENDING})
        return None

    async def complete(self, key: str, record: dict[str, Any], ttl: int = TTL_SECONDS) -> None:
        self._data[key] = (time.monotonic() + ttl, record)

    async def release(self, key: str) -> None:
        self._data.pop(key, None)


class RedisStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def reserve(self, key: str, fingerprint: str) -> dict[str, Any] | None:
        pending = json.dumps({"fingerprint": fingerprint, "status": _PENDING})
        if await self._redis.set(f"idem:{key}", pending, nx=True, ex=TTL_SECONDS):
            return None
        raw = await self._redis.get(f"idem:{key}")
        return json.loads(raw) if raw else None

    async def complete(self, key: str, record: dict[str, Any], ttl: int = TTL_SECONDS) -> None:
        await self._redis.set(f"idem:{key}", json.dumps(record), ex=ttl)

    async def release(self, key: str) -> None:
        await self._redis.delete(f"idem:{key}")


def _caller(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    org = request.headers.get("x-resana-org", "")
    # the token itself is not stored; its hash plus the org scopes the key to this caller
    return hashlib.sha256(f"{org}\0{auth}".encode()).hexdigest()[:32]


class IdempotentRoute(APIRoute):
    """Route class: POSTs sending ``Idempotency-Key`` are deduplicated. Use on effectful routers."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            key = request.headers.get("idempotency-key")
            if request.method != "POST" or not key:
                return await handler(request)
            if len(key) > 255:
                return problem_response(
                    request, 400, "invalid-idempotency-key", "Idempotency-Key too long"
                )
            store: IdempotencyStore = request.app.state.idempotency
            body = await request.body()
            fingerprint = hashlib.sha256(request.url.path.encode() + b"\0" + body).hexdigest()
            scoped = f"{_caller(request)}:{key}"
            existing = await store.reserve(scoped, fingerprint)
            if existing is not None:
                if existing["fingerprint"] != fingerprint:
                    return problem_response(
                        request, 422, "idempotency-key-reused", "Idempotency-Key reused"
                    )
                if existing["status"] == _PENDING:
                    return problem_response(
                        request, 409, "idempotency-in-progress", "Request still in progress"
                    )
                headers = {**existing["headers"], "Idempotent-Replayed": "true"}
                return Response(
                    existing["body"].encode("latin-1"),
                    status_code=existing["status"],
                    headers=headers,
                )
            try:
                response = await handler(request)
            except Problem:
                await store.release(scoped)
                raise
            if response.status_code >= 500:
                await store.release(scoped)
                return response
            raw = bytes(response.body) if hasattr(response, "body") else b""
            headers = {
                k: v
                for k, v in response.headers.items()
                if k.lower() in {"content-type", "etag", "location"}
            }
            # A replay can outlive a cancellation or a move. A private join link is
            # read from the current booking on retry, never from a cached confirmation.
            if raw and response.headers.get("content-type", "").startswith("application/json"):
                doc = json.loads(raw)
                location = doc.get("location") if isinstance(doc, dict) else None
                if (
                    isinstance(location, dict)
                    and location.get("kind", doc.get("location_kind")) in PRIVATE_LOCATIONS
                    and "url" in location
                ):
                    location.pop("url")
                    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
            await store.complete(
                scoped,
                {
                    "fingerprint": fingerprint,
                    "status": response.status_code,
                    "headers": headers,
                    "body": raw.decode("latin-1"),
                },
            )
            return response

        return route
