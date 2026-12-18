"""Plan limits from Core ``billing`` entitlements (spec §3 "سهمیه‌ها و محدودیت‌ها").

Counts and flags are read from the organisation's entitlements: ``event_types``, ``calendars``,
``schedules`` and ``pools`` are counts (``-1`` unlimited); ``team`` features (round robin, panels,
links, API) are flags. A plan downgrade never deletes data: extra event types become ``hidden``,
extra calendars stop being a source of busy time, pools turn read-only (spec §3). If Core cannot
answer, a limit is not enforced (fail open: a guest must still be able to book).
"""

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.errors import Problem
from vaght_api.models.booking import EventType, Pool
from vaght_api.models.hosting import CalendarLink, Host, Schedule
from vaght_api.platform import Platform
from vaght_api.platform.models import Entitlements

log = structlog.get_logger()

FREE_DEFAULTS = {"event_types": 1, "calendars": 1, "schedules": 1, "pools": 0}


async def entitlements(platform: Platform, tenant_id: str) -> Entitlements | None:
    try:
        return await platform.entitlements(tenant_id)
    except Problem:
        log.warning("entitlements_unavailable", tenant_id=tenant_id)
        return None


def allows_flag(ent: Entitlements | None, flag: str) -> bool:
    return ent is None or ent.has(flag) or ent.limit(flag) != 0


def limit_of(ent: Entitlements | None, key: str) -> int:
    """-1 = unlimited."""
    if ent is None:
        return -1
    if key in ent.limits:
        return ent.limits[key]
    return FREE_DEFAULTS.get(key, -1)


def refuse(what: str, **extra: object) -> Problem:
    return Problem(402, "plan-limit-reached", "Plan limit reached", detail=what, **extra)


async def ensure_event_type_slot(session: AsyncSession, platform: Platform, host: Host) -> None:
    limit = limit_of(await entitlements(platform, host.tenant_id), "event_types")
    if limit < 0:
        return
    used = await session.scalar(
        select(func.count())
        .select_from(EventType)
        .where(EventType.host_id == host.id, EventType.status.in_(("active", "hidden")))
    )
    if (used or 0) >= limit:
        raise refuse("event_types", limit=limit)


async def ensure_calendar_slot(session: AsyncSession, platform: Platform, host: Host) -> None:
    ent = await entitlements(platform, host.tenant_id)
    limit = limit_of(ent, "calendars")
    if limit < 0:
        return
    used = await session.scalar(
        select(func.count())
        .select_from(CalendarLink)
        .where(
            CalendarLink.host_id == host.id,
            CalendarLink.provider != "internal",
            CalendarLink.status != "revoked",
        )
    )
    if (used or 0) >= limit:
        raise refuse("calendars", limit=limit)


async def ensure_schedule_slot(session: AsyncSession, platform: Platform, host: Host) -> None:
    limit = limit_of(await entitlements(platform, host.tenant_id), "schedules")
    if limit < 0:
        return
    used = await session.scalar(
        select(func.count()).select_from(Schedule).where(Schedule.host_id == host.id)
    )
    if (used or 0) >= limit:
        raise refuse("schedules", limit=limit)


async def ensure_team_feature(
    platform: Platform, tenant_id: str, flag: str = "round_robin"
) -> None:
    if not allows_flag(await entitlements(platform, tenant_id), flag):
        raise refuse(flag)


async def ensure_pool_slot(session: AsyncSession, platform: Platform, tenant_id: str) -> None:
    ent = await entitlements(platform, tenant_id)
    if not allows_flag(ent, "round_robin"):
        raise refuse("round_robin")
    limit = limit_of(ent, "pools")
    if limit < 0:
        return
    used = await session.scalar(
        select(func.count()).select_from(Pool).where(Pool.tenant_id == tenant_id)
    )
    if (used or 0) >= limit:
        raise refuse("pools", limit=limit)
