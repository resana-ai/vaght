"""Shared router state: per-model EWMA stats, circuit breakers and the temperature-0 cache.

Kept in Valkey so every replica learns from every call; an in-process store stands in when no
Valkey is configured (single-process dev and unit tests).
"""

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

from redis.asyncio import Redis

_EWMA = """
local alpha = tonumber(ARGV[1])
local latency = tonumber(ARGV[2])
local ok = tonumber(ARGV[3])
local ttft = tonumber(ARGV[4])
local n = tonumber(redis.call('HGET', KEYS[1], 'n') or '0')
if n == 0 then
  redis.call('HSET', KEYS[1], 'lat', latency, 'ok', ok, 'n', 1)
  if ttft >= 0 then redis.call('HSET', KEYS[1], 'ttft', ttft) end
else
  local lat = tonumber(redis.call('HGET', KEYS[1], 'lat'))
  local succ = tonumber(redis.call('HGET', KEYS[1], 'ok'))
  if ok == 1 then lat = lat + alpha * (latency - lat) end
  succ = succ + alpha * (ok - succ)
  redis.call('HSET', KEYS[1], 'lat', lat, 'ok', succ, 'n', n + 1)
  if ttft >= 0 then
    local prev = tonumber(redis.call('HGET', KEYS[1], 'ttft') or ttft)
    redis.call('HSET', KEYS[1], 'ttft', prev + alpha * (ttft - prev))
  end
end
redis.call('EXPIRE', KEYS[1], 604800)
return 1
"""


@dataclass(slots=True)
class ModelStats:
    latency_ms: float | None = None
    success: float | None = None
    ttft_ms: float | None = None
    samples: int = 0


@dataclass(slots=True)
class BreakerState:
    state: str = "closed"
    open_until: float = 0.0
    failures: int = 0
    reason: str = ""


class RouterState(Protocol):
    async def stats(self, models: list[str]) -> dict[str, ModelStats]: ...
    async def observe(
        self, model: str, *, latency_ms: float, ok: bool, ttft_ms: float | None, alpha: float
    ) -> None: ...
    async def breaker(self, model: str) -> BreakerState: ...
    async def set_breaker(self, model: str, state: BreakerState, ttl: float) -> None: ...
    async def claim_probe(self, model: str, ttl: float) -> bool: ...
    async def cache_get(self, key: str) -> dict[str, Any] | None: ...
    async def cache_set(self, key: str, value: dict[str, Any], ttl: int) -> None: ...
    async def close(self) -> None: ...


class MemoryState:
    def __init__(self) -> None:
        self._stats: dict[str, ModelStats] = {}
        self._breakers: dict[str, tuple[BreakerState, float]] = {}
        self._probes: dict[str, float] = {}
        self._cache: dict[str, tuple[dict[str, Any], float]] = {}
        self._lock = asyncio.Lock()

    async def stats(self, models: list[str]) -> dict[str, ModelStats]:
        return {m: self._stats.get(m, ModelStats()) for m in models}

    async def observe(
        self, model: str, *, latency_ms: float, ok: bool, ttft_ms: float | None, alpha: float
    ) -> None:
        async with self._lock:
            current = self._stats.get(model)
            if current is None or current.samples == 0:
                self._stats[model] = ModelStats(latency_ms, 1.0 if ok else 0.0, ttft_ms, 1)
                return
            if ok and current.latency_ms is not None:
                current.latency_ms += alpha * (latency_ms - current.latency_ms)
            current.success = (current.success or 0.0) + alpha * (
                (1.0 if ok else 0.0) - (current.success or 0.0)
            )
            if ttft_ms is not None:
                current.ttft_ms = (
                    ttft_ms
                    if current.ttft_ms is None
                    else current.ttft_ms + alpha * (ttft_ms - current.ttft_ms)
                )
            current.samples += 1

    async def breaker(self, model: str) -> BreakerState:
        found = self._breakers.get(model)
        if found is None or found[1] < time.time():
            return BreakerState()
        state = found[0]
        return BreakerState(state.state, state.open_until, state.failures, state.reason)

    async def set_breaker(self, model: str, state: BreakerState, ttl: float) -> None:
        self._breakers[model] = (state, time.time() + max(ttl, 1.0))

    async def claim_probe(self, model: str, ttl: float) -> bool:
        async with self._lock:
            now = time.time()
            if self._probes.get(model, 0.0) > now:
                return False
            self._probes[model] = now + ttl
            return True

    async def cache_get(self, key: str) -> dict[str, Any] | None:
        found = self._cache.get(key)
        if found is None or found[1] < time.time():
            return None
        return found[0]

    async def cache_set(self, key: str, value: dict[str, Any], ttl: int) -> None:
        if len(self._cache) > 2000:
            now = time.time()
            self._cache = {k: v for k, v in self._cache.items() if v[1] > now}
        self._cache[key] = (value, time.time() + ttl)

    async def close(self) -> None:
        return None


class ValkeyState:
    def __init__(self, url: str) -> None:
        self._redis = Redis.from_url(url, decode_responses=True)
        self._ewma = self._redis.register_script(_EWMA)

    async def stats(self, models: list[str]) -> dict[str, ModelStats]:
        pipe = self._redis.pipeline(transaction=False)
        for model in models:
            pipe.hgetall(f"ai:stats:{model}")
        rows = await pipe.execute()
        out: dict[str, ModelStats] = {}
        for model, row in zip(models, rows, strict=True):
            out[model] = (
                ModelStats(
                    float(row["lat"]) if "lat" in row else None,
                    float(row["ok"]) if "ok" in row else None,
                    float(row["ttft"]) if "ttft" in row else None,
                    int(row.get("n", 0)),
                )
                if row
                else ModelStats()
            )
        return out

    async def observe(
        self, model: str, *, latency_ms: float, ok: bool, ttft_ms: float | None, alpha: float
    ) -> None:
        await self._ewma(
            keys=[f"ai:stats:{model}"],
            args=[alpha, latency_ms, 1 if ok else 0, -1 if ttft_ms is None else ttft_ms],
        )

    async def breaker(self, model: str) -> BreakerState:
        row = await self._redis.hgetall(f"ai:breaker:{model}")
        if not row:
            return BreakerState()
        return BreakerState(
            str(row.get("state", "closed")),
            float(row.get("open_until", 0)),
            int(row.get("failures", 0)),
            str(row.get("reason", "")),
        )

    async def set_breaker(self, model: str, state: BreakerState, ttl: float) -> None:
        key = f"ai:breaker:{model}"
        pipe = self._redis.pipeline(transaction=True)
        pipe.hset(
            key,
            mapping={
                "state": state.state,
                "open_until": state.open_until,
                "failures": state.failures,
                "reason": state.reason[:200],
            },
        )
        pipe.expire(key, max(int(ttl), 1))
        await pipe.execute()

    async def claim_probe(self, model: str, ttl: float) -> bool:
        return bool(await self._redis.set(f"ai:probe:{model}", "1", nx=True, ex=max(int(ttl), 1)))

    async def cache_get(self, key: str) -> dict[str, Any] | None:
        raw = await self._redis.get(f"ai:cache:{key}")
        return json.loads(raw) if raw else None

    async def cache_set(self, key: str, value: dict[str, Any], ttl: int) -> None:
        await self._redis.set(f"ai:cache:{key}", json.dumps(value, ensure_ascii=False), ex=ttl)

    async def close(self) -> None:
        await self._redis.aclose()


def build_state(redis_url: str | None) -> RouterState:
    return ValkeyState(redis_url) if redis_url else MemoryState()
