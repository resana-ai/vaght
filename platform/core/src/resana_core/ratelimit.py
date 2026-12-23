import asyncio
import time
from collections import defaultdict, deque
from typing import Protocol

from redis.asyncio import Redis


class RateLimiter(Protocol):
    async def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]: ...


class MemoryRateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        async with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] > window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                return False, int(window_seconds - (now - bucket[0])) + 1
            bucket.append(now)
            return True, 0


class RedisRateLimiter:
    def __init__(self, url: str) -> None:
        self._redis = Redis.from_url(url)

    async def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        bucket = f"rl:{key}:{int(time.time() // window_seconds)}"
        count = await self._redis.incr(bucket)
        if count == 1:
            await self._redis.expire(bucket, window_seconds)
        if count > limit:
            ttl = await self._redis.ttl(bucket)
            return False, max(int(ttl), 1)
        return True, 0

    async def close(self) -> None:
        await self._redis.aclose()
