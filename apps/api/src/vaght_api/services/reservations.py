"""Temporary slot reservations while a guest fills in the form (spec §3 "رزرو موقت حین فرم").

Five minutes (fifteen for a paid meeting), kept in Valkey with a TTL (an in-memory store without
it). A reservation hides the time from everybody else; the booking itself is protected by the
database, so this store is a courtesy to the guest and never the last line of defence.
One reservation per device and event type.
"""

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from redis.asyncio import Redis

from vaght_api.ids import new_id

TTL_SECONDS = 300
PAID_TTL_SECONDS = 900


@dataclass(frozen=True, slots=True)
class Reservation:
    id: str
    event_type_id: str
    host_ids: tuple[str, ...]
    start: datetime
    end: datetime
    device: str
    expires_at: float


class ReservationStore(Protocol):
    async def reserve(
        self,
        *,
        event_type_id: str,
        host_ids: tuple[str, ...],
        start: datetime,
        end: datetime,
        device: str,
        ttl: int = TTL_SECONDS,
    ) -> Reservation: ...
    async def get(self, reservation_id: str) -> Reservation | None: ...
    async def release(self, reservation_id: str) -> None: ...
    async def active(
        self, host_ids: tuple[str, ...], *, exclude_device: str | None
    ) -> list[Reservation]: ...


def _pack(r: Reservation) -> str:
    return json.dumps(
        {
            "id": r.id,
            "t": r.event_type_id,
            "h": list(r.host_ids),
            "s": r.start.isoformat(),
            "e": r.end.isoformat(),
            "d": r.device,
            "x": r.expires_at,
        }
    )


def _unpack(raw: str | bytes) -> Reservation:
    v = json.loads(raw)
    return Reservation(
        v["id"],
        v["t"],
        tuple(v["h"]),
        datetime.fromisoformat(v["s"]).astimezone(UTC),
        datetime.fromisoformat(v["e"]).astimezone(UTC),
        v["d"],
        float(v["x"]),
    )


class MemoryReservations:
    def __init__(self) -> None:
        self._items: dict[str, Reservation] = {}

    def _prune(self) -> None:
        now = time.time()
        for key in [k for k, r in self._items.items() if r.expires_at <= now]:
            del self._items[key]

    async def reserve(
        self,
        *,
        event_type_id: str,
        host_ids: tuple[str, ...],
        start: datetime,
        end: datetime,
        device: str,
        ttl: int = TTL_SECONDS,
    ) -> Reservation:
        self._prune()
        for key, old in list(self._items.items()):
            if old.device == device and old.event_type_id == event_type_id:
                del self._items[key]  # one at a time per device and meeting type
        item = Reservation(
            new_id("srv"), event_type_id, host_ids, start, end, device, time.time() + ttl
        )
        self._items[item.id] = item
        return item

    async def get(self, reservation_id: str) -> Reservation | None:
        self._prune()
        return self._items.get(reservation_id)

    async def release(self, reservation_id: str) -> None:
        self._items.pop(reservation_id, None)

    async def active(
        self, host_ids: tuple[str, ...], *, exclude_device: str | None
    ) -> list[Reservation]:
        self._prune()
        return [
            r
            for r in self._items.values()
            if set(r.host_ids) & set(host_ids) and r.device != exclude_device
        ]


class RedisReservations:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def reserve(
        self,
        *,
        event_type_id: str,
        host_ids: tuple[str, ...],
        start: datetime,
        end: datetime,
        device: str,
        ttl: int = TTL_SECONDS,
    ) -> Reservation:
        slot = f"rsv:dev:{device}:{event_type_id}"
        old = await self._redis.get(slot)
        if old:
            await self.release(old.decode() if isinstance(old, bytes) else old)
        item = Reservation(
            new_id("srv"), event_type_id, host_ids, start, end, device, time.time() + ttl
        )
        async with self._redis.pipeline() as pipe:
            pipe.set(f"rsv:{item.id}", _pack(item), ex=ttl)
            pipe.set(slot, item.id, ex=ttl)
            for host in host_ids:
                pipe.zadd(f"rsv:host:{host}", {item.id: item.expires_at})
                pipe.expire(f"rsv:host:{host}", PAID_TTL_SECONDS + 60)
            await pipe.execute()
        return item

    async def get(self, reservation_id: str) -> Reservation | None:
        raw = await self._redis.get(f"rsv:{reservation_id}")
        return _unpack(raw) if raw else None

    async def release(self, reservation_id: str) -> None:
        item = await self.get(reservation_id)
        await self._redis.delete(f"rsv:{reservation_id}")
        if item:
            for host in item.host_ids:
                await self._redis.zrem(f"rsv:host:{host}", reservation_id)

    async def active(
        self, host_ids: tuple[str, ...], *, exclude_device: str | None
    ) -> list[Reservation]:
        found: dict[str, Reservation] = {}
        now = time.time()
        for host in host_ids:
            await self._redis.zremrangebyscore(f"rsv:host:{host}", 0, now)
            for rid in await self._redis.zrange(f"rsv:host:{host}", 0, -1):
                item = await self.get(rid.decode() if isinstance(rid, bytes) else str(rid))
                if item and item.device != exclude_device:
                    found[item.id] = item
        return list(found.values())
