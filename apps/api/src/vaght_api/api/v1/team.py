"""Teams: pools, organisation settings and closures, embeds, reports, exports, closure handling."""

from datetime import datetime, timedelta
from typing import Annotated, Any

import segno
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from vaght_api import clock
from vaght_api.access import Access, access
from vaght_api.api.v1.host import IfMatch
from vaght_api.concurrency import check_if_match, set_etag
from vaght_api.deps import PlatformDep, TenantDB
from vaght_api.domain.statuses import ACTIVE
from vaght_api.errors import Problem, problem_responses
from vaght_api.ids import new_id
from vaght_api.models.booking import Booking, EventType, Guest, Pool, PoolMember
from vaght_api.models.hosting import Host, OrgSettings
from vaght_api.models.ops import ClosureProposal, EmbedConfig, Operation, OrgClosure, SuddenClosure
from vaght_api.pagination import Cursor, decode_cursor, encode_cursor
from vaght_api.problems import not_found
from vaght_api.schemas import host as s
from vaght_api.services import bookings, closures, plans, pools, reports
from vaght_api.services.common import get
from vaght_api.services.events import audit
from vaght_api.services.public import embed_target
from vaght_api.services.reminders import queue_message
from vaght_api.settings import get_settings

router = APIRouter()
STD = problem_responses(401, 403, 404, 409, 422)
ZERO = timedelta(0)


# --- pools --------------------------------------------------------------------------------------------


def pool_out(p: Pool, members: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out = {
        "id": p.id,
        "name": p.name,
        "strategy": p.strategy,
        "coordinator_ids": p.coordinator_ids,
        "status": p.status,
        "version": p.version,
        "created_at": p.created_at,
    }
    if members is not None:
        out["members"] = members
    return out


def _pool_rights(who: Access, pool: Pool) -> None:
    who.require_member()
    who.require_coordinator(pool.coordinator_ids)


@router.get("/pools", tags=["pools"], responses=STD)
async def list_pools(
    who: Annotated[Access, Depends(access("vaght.teams:write"))], session: TenantDB
) -> Any:
    who.require_member()
    if not who.can_coordinate():
        raise Problem(403, "forbidden", "Only coordinators can see pools")
    rows = (
        await session.scalars(
            select(Pool).where(Pool.tenant_id == who.tenant_id).order_by(Pool.created_at)
        )
    ).all()
    return {"items": [pool_out(p, await pools.members_view(session, p)) for p in rows]}


@router.post("/pools", status_code=201, tags=["pools"], responses=STD)
async def create_pool(
    body: s.PoolIn,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    who.require_member()
    who.require_coordinator()
    await plans.ensure_pool_slot(session, platform, who.tenant_id)
    now = clock.now()
    org = await session.get(OrgSettings, who.tenant_id)
    pool = Pool(
        id=new_id("pool"),
        tenant_id=who.tenant_id,
        name=body.name,
        strategy=body.strategy or (org.pool_strategy_default if org else "balanced"),
        coordinator_ids=body.coordinator_ids or [who.user_id],
        created_at=now,
        updated_at=now,
    )
    session.add(pool)
    await session.flush()
    audit(session, who.principal, tenant_id=who.tenant_id, action="pool.created", target=pool.id)
    set_etag(response, pool.version)
    return pool_out(pool, [])


@router.get("/pools/{pool_id}", tags=["pools"], responses=STD)
async def get_pool(
    pool_id: str,
    response: Response,
    who: Annotated[Access, Depends(access("vaght.teams:write"))],
    session: TenantDB,
) -> Any:
    pool = await get(session, Pool, pool_id)
    _pool_rights(who, pool)
    set_etag(response, pool.version)
    return pool_out(pool, await pools.members_view(session, pool))


@router.patch("/pools/{pool_id}", tags=["pools"], responses=STD)
async def patch_pool(
    pool_id: str,
    body: s.PoolPatch,
    request: Request,
    response: Response,
    if_match: IfMatch,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Any:
    pool = await get(session, Pool, pool_id, lock=True)
    _pool_rights(who, pool)
    check_if_match(if_match, pool.version)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(pool, key, value)
    pool.version += 1
    request.app.state.slot_cache.invalidate()
    set_etag(response, pool.version)
    return pool_out(pool, await pools.members_view(session, pool))


@router.delete("/pools/{pool_id}", status_code=204, tags=["pools"], responses=STD)
async def delete_pool(
    pool_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Response:
    pool = await get(session, Pool, pool_id, lock=True)
    who.require_admin()
    if await session.scalar(
        select(func.count())
        .select_from(EventType)
        .where(EventType.pool_id == pool.id, EventType.status != "archived")
    ):
        raise Problem(409, "conflict", "Event types still use this pool")
    await session.delete(pool)
    request.app.state.slot_cache.invalidate()
    return Response(status_code=204)


@router.post(
    "/pools/{pool_id}/members",
    status_code=201,
    tags=["pools"],
    responses=STD,
    summary="Add a member; one without a calendar is flagged «no busy data» and needs an admin's approval",
)
async def add_member(
    pool_id: str,
    body: s.MemberIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Any:
    pool = await get(session, Pool, pool_id, lock=True)
    _pool_rights(who, pool)
    host = await get(session, Host, body.host_id)
    if body.approve_no_busy:
        who.require_admin()
    await pools.add_member(
        session,
        pool,
        host,
        weight=body.weight,
        priority=body.priority,
        daily_cap=body.daily_cap,
        weekly_cap=body.weekly_cap,
        approve_no_busy=body.approve_no_busy,
    )
    await session.flush()
    request.app.state.slot_cache.invalidate()
    return pool_out(pool, await pools.members_view(session, pool))


@router.patch(
    "/pools/{pool_id}/members/{host_id}",
    tags=["pools"],
    responses=STD,
    summary="Weight, priority, caps, a pause (leave) or approval",
)
async def patch_member(
    pool_id: str,
    host_id: str,
    body: s.MemberPatch,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Any:
    pool = await get(session, Pool, pool_id)
    _pool_rights(who, pool)
    member = await session.get(PoolMember, (pool_id, host_id))
    if member is None:
        raise not_found()
    changes = body.model_dump(exclude_unset=True)
    if body.paused_until is not None and body.paused_until.tzinfo is None:
        raise Problem(422, "validation-error", "Pause end requires a time zone")
    if "approve_no_busy" in changes:
        who.require_admin()
        member.no_busy_approved = bool(changes.pop("approve_no_busy"))
    for key, value in changes.items():
        setattr(member, key, value)
    request.app.state.slot_cache.invalidate()
    return pool_out(pool, await pools.members_view(session, pool))


@router.get("/pools/{pool_id}/members/{host_id}/coverage", tags=["pools"], responses=STD)
async def coverage(
    pool_id: str,
    host_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    cursor: Cursor = None,
) -> dict[str, Any]:
    """Review conflicts during a pause. Personal meetings disclose only the occupied interval."""
    pool = await get(session, Pool, pool_id)
    _pool_rights(who, pool)
    if "vaght.bookings:read" not in who.principal.scopes:
        raise Problem(403, "insufficient-scope", "Booking access required")
    member = await session.get(PoolMember, (pool_id, host_id))
    host = await get(session, Host, host_id)
    if member is None:
        raise not_found()
    now = clock.now()
    until = member.paused_until
    result: dict[str, Any] = {
        "host": host.display_name,
        "zone": host.time_zone,
        "until": until,
        "items": [],
        "next_cursor": None,
    }
    if not until or until <= now:
        return result
    stmt = (
        select(Booking, EventType, func.md5(Booking.id))
        .join(EventType, EventType.id == Booking.event_type_id)
        .where(
            Booking.tenant_id == who.tenant_id,
            EventType.tenant_id == who.tenant_id,
            Booking.host_ids.contains([host_id]),
            Booking.status.in_(tuple(ACTIVE)),
            Booking.start_at > now,
            Booking.start_at < until,
        )
    )
    # The opaque cursor must never contain a private meeting's actual booking id.
    tie = func.md5(Booking.id)
    if cursor:
        at, key = decode_cursor(cursor)
        stmt = stmt.where((Booking.start_at > at) | ((Booking.start_at == at) & (tie > key)))
    rows = (await session.execute(stmt.order_by(Booking.start_at, tie).limit(limit + 1))).all()
    for b, et, _ in rows[:limit]:
        personal = et.owner_kind != "team"
        can_read = not personal and who.can_coordinate(et.coordinator_ids)
        available = []
        if (
            can_read
            and (
                et.pool_id == pool_id or any(p["pool_id"] == pool_id for p in et.pool_any_of or [])
            )
            and b.duration_min in et.durations
        ):
            plan, choices = await bookings.coverage_options(
                session, b, et, host_id, request.app.state.reservations, now
            )
            members = {
                m.host_id for p in plan.team.pools if p.pool_id == pool_id for m in p.members
            }
            available = [
                {"host_id": h, "name": plan.hosts[h].display_name, "available": allowed}
                for h, allowed in choices.items()
                if h in members
            ]
        result["items"].append(
            {
                "booking_id": b.id if can_read else None,
                "title": et.title if can_read else None,
                "kind": "personal" if personal else "team",
                "start": b.start_at,
                "end": b.end_at,
                "version": b.version if can_read else None,
                "can_reassign": can_read and "vaght.bookings:write" in who.principal.scopes,
                "candidates": available,
            }
        )
    if len(rows) > limit:
        last = rows[limit - 1][0]
        result["next_cursor"] = encode_cursor(last.start_at, rows[limit - 1][2])
    return result


@router.delete("/pools/{pool_id}/members/{host_id}", status_code=204, tags=["pools"], responses=STD)
async def remove_member(
    pool_id: str,
    host_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Response:
    pool = await get(session, Pool, pool_id)
    _pool_rights(who, pool)
    await pools.remove_member(session, pool_id, host_id)
    request.app.state.slot_cache.invalidate()
    return Response(status_code=204)


@router.get(
    "/pools/{pool_id}/fairness",
    tags=["pools"],
    responses=STD,
    summary="Bookings per member against their weight, last 30 days",
)
async def fairness(
    pool_id: str, who: Annotated[Access, Depends(access("vaght.reports:read"))], session: TenantDB
) -> Any:
    pool = await get(session, Pool, pool_id)
    _pool_rights(who, pool)
    return await pools.fairness(session, pool)


# --- organisation ----------------------------------------------------------------------------------------


def org_out(o: OrgSettings) -> dict[str, Any]:
    return {
        c.name: getattr(o, c.name)
        for c in OrgSettings.__table__.columns
        if c.name not in {"created_at", "updated_at"}
    }


async def _org(session: TenantDB, tenant_id: str) -> OrgSettings:
    row = await session.get(OrgSettings, tenant_id)
    if row is None:
        row = OrgSettings(tenant_id=tenant_id, created_at=clock.now(), updated_at=clock.now())
        session.add(row)
        await session.flush()
    return row


@router.get("/org/settings", tags=["org"], responses=STD)
async def get_org_settings(
    response: Response,
    who: Annotated[Access, Depends(access("vaght.teams:write"))],
    session: TenantDB,
) -> Any:
    who.require_admin()
    row = await _org(session, who.tenant_id)
    set_etag(response, row.version)
    return org_out(row)


@router.patch("/org/settings", tags=["org"], responses=STD)
async def patch_org_settings(
    body: s.OrgSettingsPatch,
    request: Request,
    response: Response,
    if_match: IfMatch,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Any:
    who.require_admin()
    row = await _org(session, who.tenant_id)
    check_if_match(if_match, row.version)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("slug"):
        clash = await session.scalar(
            select(func.count())
            .select_from(OrgSettings)
            .where(
                func.lower(OrgSettings.slug) == changes["slug"],
                OrgSettings.tenant_id != who.tenant_id,
            )
        )
        if clash:
            raise Problem(409, "conflict", "This team address is taken")
    for key, value in changes.items():
        setattr(row, key, value)
    row.version += 1
    request.app.state.slot_cache.invalidate()
    set_etag(response, row.version)
    return org_out(row)


@router.get("/org/team-page", tags=["org"], responses=STD)
async def get_team_page(
    who: Annotated[Access, Depends(access("vaght.teams:write"))], session: TenantDB
) -> Any:
    who.require_admin()
    row = await _org(session, who.tenant_id)
    return {
        "slug": row.slug,
        "display_name": row.display_name,
        "show_members": row.show_members,
        "enabled": row.team_page_enabled,
        "url": f"{str(get_settings().web_url).rstrip('/')}/t/{row.slug}" if row.slug else None,
    }


@router.patch("/org/team-page", tags=["org"], responses=STD)
async def patch_team_page(
    body: s.OrgSettingsPatch,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Any:
    who.require_admin()
    row = await _org(session, who.tenant_id)
    for key in ("slug", "display_name", "show_members", "team_page_enabled"):
        if key in body.model_fields_set:
            setattr(row, key, getattr(body, key))
    row.version += 1
    request.app.state.slot_cache.invalidate()
    return {
        "slug": row.slug,
        "display_name": row.display_name,
        "show_members": row.show_members,
        "enabled": row.team_page_enabled,
    }


@router.get("/org/closures", tags=["org"], responses=STD)
async def list_org_closures(
    who: Annotated[Access, Depends(access("vaght.teams:write"))], session: TenantDB
) -> Any:
    who.require_member()
    rows = (
        await session.scalars(
            select(OrgClosure)
            .where(OrgClosure.tenant_id == who.tenant_id)
            .order_by(OrgClosure.created_at.desc())
        )
    ).all()
    return {
        "items": [
            {"id": c.id, "title": c.title, "dates": c.dates, "applies_to": c.applies_to}
            for c in rows
        ]
    }


@router.post(
    "/org/closures",
    status_code=201,
    tags=["org"],
    responses=STD,
    summary="Company days off: they close team event types (and members' hours)",
)
async def create_org_closure(
    body: s.OrgClosureIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Any:
    who.require_admin()
    now = clock.now()
    row = OrgClosure(
        id=new_id("ocl"),
        tenant_id=who.tenant_id,
        dates=sorted(set(body.dates)),
        title=body.title,
        applies_to=body.applies_to,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    request.app.state.slot_cache.invalidate()
    return {"id": row.id, "title": row.title, "dates": row.dates, "applies_to": row.applies_to}


@router.delete("/org/closures/{closure_id}", status_code=204, tags=["org"], responses=STD)
async def delete_org_closure(
    closure_id: str,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.teams:write", human=True))],
    session: TenantDB,
) -> Response:
    who.require_admin()
    row = await get(session, OrgClosure, closure_id)
    await session.delete(row)
    request.app.state.slot_cache.invalidate()
    return Response(status_code=204)


# --- embeds and QR ---------------------------------------------------------------------------------------------


def embed_out(e: EmbedConfig) -> dict[str, Any]:
    base = str(get_settings().web_url).rstrip("/")
    return {
        "id": e.id,
        "owner": e.owner_kind,
        "target": e.target_kind,
        "event_type_id": e.event_type_id,
        "theme": e.theme,
        "allowed_origins": e.allowed_origins,
        "hide_header": e.hide_header,
        "iframe": f'<iframe src="{base}/embed/{e.id}" style="width:100%;border:0" loading="lazy" title="رزرو وقت"></iframe>',
        "script": f'<script async src="{base}/embed.js" data-vaght="{e.id}"></script>',
    }


@router.get("/embeds", tags=["embeds"], responses=STD)
async def list_embeds(
    who: Annotated[Access, Depends(access("vaght.event_types:read"))], session: TenantDB
) -> Any:
    who.require_member()
    stmt = select(EmbedConfig).where(EmbedConfig.tenant_id == who.tenant_id)
    if not who.is_admin:
        stmt = stmt.where(EmbedConfig.host_id == (who.host.id if who.host else ""))
    return {"items": [embed_out(e) for e in (await session.scalars(stmt)).all()]}


@router.post("/embeds", status_code=201, tags=["embeds"], responses=STD)
async def create_embed(
    body: s.EmbedIn,
    who: Annotated[Access, Depends(access("vaght.event_types:write", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    host = who.require_host()
    if body.target == "event_type" and not body.event_type_id:
        raise Problem(422, "validation-error", "Choose an event type to embed")
    ent = await plans.entitlements(platform, who.tenant_id)
    if plans.limit_of(ent, "embeds") >= 0:
        count = await session.scalar(
            select(func.count()).select_from(EmbedConfig).where(EmbedConfig.host_id == host.id)
        )
        if (count or 0) >= max(1, plans.limit_of(ent, "embeds")):
            raise plans.refuse("embeds")
    if body.event_type_id:
        et = await get(session, EventType, body.event_type_id)
        if et.host_id != host.id and et.owner_kind != "team":
            raise not_found()
    now = clock.now()
    row = EmbedConfig(
        id=new_id("emb"),
        tenant_id=who.tenant_id,
        owner_kind="host",
        host_id=host.id,
        target_kind=body.target,
        event_type_id=body.event_type_id,
        theme=body.theme,
        allowed_origins=[o.rstrip("/") for o in body.allowed_origins],
        hide_header=body.hide_header,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    return embed_out(row)


@router.patch("/embeds/{embed_id}", tags=["embeds"], responses=STD)
async def patch_embed(
    embed_id: str,
    body: s.EmbedPatch,
    who: Annotated[Access, Depends(access("vaght.event_types:write", human=True))],
    session: TenantDB,
) -> Any:
    row = await get(session, EmbedConfig, embed_id)
    if row.host_id != (who.host.id if who.host else None) and not who.is_admin:
        raise not_found()
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(row, key, [o.rstrip("/") for o in value] if key == "allowed_origins" else value)
    return embed_out(row)


@router.get(
    "/embeds/{embed_id}/qr",
    tags=["embeds"],
    responses=STD,
    response_class=Response,
    summary="QR code of the page or the event type (svg or png)",
)
async def embed_qr(
    embed_id: str,
    who: Annotated[Access, Depends(access("vaght.event_types:read"))],
    session: TenantDB,
    format: Annotated[str, Query(pattern="^(svg|png)$")] = "svg",
) -> Response:
    row = await get(session, EmbedConfig, embed_id)
    host = await get(session, Host, row.host_id or "")
    if who.host is None or who.host.id != host.id:
        raise not_found()
    slug, team_slug = await embed_target(session, row, host)
    path = f"/t/{team_slug}" if team_slug else f"/{host.username}"
    if slug:
        path += f"/{slug}"
    qr = segno.make(f"{str(get_settings().web_url).rstrip('/')}{path}", error="m")
    import io

    buffer = io.BytesIO()
    qr.save(buffer, kind=format, scale=8, border=2)
    return Response(
        buffer.getvalue(), media_type="image/svg+xml" if format == "svg" else "image/png"
    )


# --- reports and exports ----------------------------------------------------------------------------------------


def _range(from_: datetime | None, to: datetime | None) -> tuple[datetime, datetime]:
    now = clock.now()
    lo, hi = from_ or now - timedelta(days=30), to or now + timedelta(days=30)
    if lo.tzinfo is None or hi.tzinfo is None:
        raise Problem(422, "validation-error", "from and to must include a UTC offset")
    if hi <= lo or hi - lo > timedelta(days=400):
        raise Problem(422, "validation-error", "from and to: at most 400 days")
    return lo, hi


@router.get(
    "/reports/overview",
    tags=["reports"],
    responses=STD,
    summary="Bookings, cancellations, no-shows, lead time and conversion",
)
async def overview_report(
    request: Request,
    who: Annotated[Access, Depends(access("vaght.reports:read"))],
    session: TenantDB,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    group_by: Annotated[str, Query(pattern="^(day|week|month)$")] = "week",
    cal: Annotated[str, Query(pattern="^(jalali|gregorian)$")] = "jalali",
) -> Any:
    who.require_member() if not who.is_viewer else None
    lo, hi = _range(from_, to)
    if who.host is None and not (who.is_admin or who.is_viewer):
        raise Problem(404, "not-found", "No booking page yet")
    own = who.host.id if who.host and not (who.is_admin or who.is_viewer) else None
    views = await _views(session, who, own, lo, hi)
    return await reports.overview(
        session,
        tenant_id=who.tenant_id,
        host_id=own,
        start=lo,
        end=hi,
        group_by=group_by,
        cal=cal,
        tz=who.host.time_zone if who.host else "Asia/Tehran",
        views=views,
    )


async def _views(
    session: TenantDB, who: Access, host_id: str | None, lo: datetime, hi: datetime
) -> dict[str, int]:
    from sqlalchemy import text

    stmt = (
        "SELECT key, sum(count) FROM rate_counters WHERE key LIKE 'view:%%' "
        "AND window_start >= :lo AND window_start < :hi GROUP BY key"
    )
    rows = (await session.execute(text(stmt), {"lo": lo, "hi": hi})).all()
    wanted = {
        e.id
        for e in (
            await session.scalars(
                select(EventType).where(
                    EventType.tenant_id == who.tenant_id,
                    *([EventType.host_id == host_id] if host_id else []),
                )
            )
        ).all()
    }
    return {k: int(v) for k, v in rows if k.split(":", 1)[1] in wanted}


@router.get(
    "/reports/team",
    tags=["reports"],
    responses=STD,
    summary="Load per member, fairness, caps and the busy hours",
)
async def team_report(
    who: Annotated[Access, Depends(access("vaght.reports:read"))],
    session: TenantDB,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
) -> Any:
    if not (who.is_admin or who.is_viewer or who.is_recruiter):
        raise Problem(403, "forbidden", "Team reports are for admins and viewers")
    lo, hi = _range(from_, to)
    return await reports.team(
        session,
        tenant_id=who.tenant_id,
        start=lo,
        end=hi,
        tz=who.host.time_zone if who.host else "Asia/Tehran",
    )


@router.get("/reports/reminders", tags=["reports"], responses=STD)
async def reminders_report(
    who: Annotated[Access, Depends(access("vaght.reports:read"))],
    session: TenantDB,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
) -> Any:
    who.require_member()
    lo, hi = _range(from_, to)
    return await reports.reminders(session, tenant_id=who.tenant_id, start=lo, end=hi)


@router.post(
    "/exports",
    status_code=202,
    tags=["reports"],
    responses=STD,
    summary="Export bookings as CSV or JSON (an asynchronous operation)",
)
async def create_export(
    body: s.ExportIn,
    request: Request,
    who: Annotated[Access, Depends(access("vaght.reports:read", human=True))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    who.require_member()
    if not who.is_admin:
        who.require_host()
    if body.group_by:
        if body.format != "csv" or body.include_contact or body.status is not None:
            raise Problem(
                422,
                "validation-error",
                "Grouped exports require CSV without contact or status options",
            )
        if body.from_ is None or body.to is None:
            raise Problem(422, "validation-error", "Grouped exports require from and to")
        _range(body.from_, body.to)
    elif any(value is not None and value.tzinfo is None for value in (body.from_, body.to)):
        raise Problem(422, "validation-error", "from and to must include a UTC offset")
    from vaght_api.ratelimit import check

    await check(request, None, "exports", who.user_id)
    op = reports.new_operation(
        who.tenant_id,
        "export",
        {
            "format": body.format,
            "status": body.status,
            "from": body.from_.isoformat() if body.from_ else None,
            "to": body.to.isoformat() if body.to else None,
            "include_contact": body.include_contact,
            "group_by": body.group_by,
            "cal": body.cal,
            "time_zone": who.host.time_zone if who.host else "Asia/Tehran",
        },
        who.user_id,
    )
    session.add(op)
    await session.flush()
    await reports.run_export(
        session,
        platform,
        op,
        user_id=who.user_id,
        host_id=who.host.id if who.host else None,
        is_admin=who.is_admin,
    )
    return await _op_out(platform, op)


async def _op_out(platform: Any, op: Operation) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": op.id,
        "kind": op.kind,
        "status": op.status,
        "expires_at": op.expires_at,
        "created_at": op.created_at,
        "error": op.error,
    }
    if op.status == "done" and op.result_file_id:
        out["url"] = await platform.file_url(op.result_file_id, ttl_seconds=7 * 24 * 3600)
    return out


@router.get("/operations/{operation_id}", tags=["reports"], responses=STD)
async def get_operation(
    operation_id: str,
    who: Annotated[Access, Depends(access("vaght.reports:read"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    op = await get(session, Operation, operation_id)
    if op.created_by != who.user_id:
        raise not_found()
    return await _op_out(platform, op)


# --- sudden closures from the host's side -----------------------------------------------------------------------------


@router.get(
    "/sudden-closures/{closure_id}/impact",
    tags=["closures"],
    responses=STD,
    summary="Which of my (or my team's) bookings a sudden closure touches",
)
async def impact(
    closure_id: str,
    who: Annotated[Access, Depends(access("vaght.bookings:read"))],
    session: TenantDB,
) -> Any:
    closure = await _closure(session, closure_id)
    host_ids = None if (who.is_admin or who.is_recruiter) else [who.require_host().id]
    rows = await closures.impacted(session, closure, host_ids=host_ids)
    proposals = {
        p.booking_id: p
        for p in (
            await session.scalars(
                select(ClosureProposal).where(ClosureProposal.closure_id == closure.id)
            )
        ).all()
    }
    out = []
    for b in rows:
        guest = await session.scalar(select(Guest).where(Guest.booking_id == b.id))
        et = await session.get(EventType, b.event_type_id)
        out.append(
            {
                "booking_id": b.id,
                "start": b.start_at,
                "title": et.title if et else "",
                "guest_name": guest.name if guest else None,
                "location_kind": b.location_kind,
                "in_person": b.location_kind == "in_person",
                "proposal": proposals[b.id].status if b.id in proposals else None,
            }
        )
    return {
        "closure": {
            "id": closure.id,
            "dates": closure.dates,
            "regions": closure.regions,
            "scopes": closure.scopes,
            "cause": closure.cause,
            "source_url": closure.source_url,
            "status": closure.status,
        },
        "bookings": out,
    }


async def _closure(session: TenantDB, closure_id: str) -> SuddenClosure:
    from vaght_api.services.common import find_across_tenants

    row = await find_across_tenants(
        session,
        select(SuddenClosure).where(
            SuddenClosure.id == closure_id, SuddenClosure.status != "draft"
        ),
    )
    if row is None:
        raise not_found()
    return row


@router.post(
    "/sudden-closures/{closure_id}/propose-reschedule",
    tags=["closures"],
    responses=STD,
    summary="Offer the guests of the affected bookings three new times",
)
async def propose_reschedule(
    closure_id: str,
    body: s.ProposeIn,
    who: Annotated[Access, Depends(access("vaght.bookings:write", human=True))],
    session: TenantDB,
) -> Any:
    closure = await _closure(session, closure_id)
    host_ids = None if (who.is_admin or who.is_recruiter) else [who.require_host().id]
    affected = {b.id: b for b in await closures.impacted(session, closure, host_ids=host_ids)}
    wanted = (
        list(affected)
        if body.all or not body.booking_ids
        else [b for b in body.booking_ids if b in affected]
    )
    sent = 0
    for booking_id in wanted:
        booking = affected[booking_id]
        et = await session.get(EventType, booking.event_type_id)
        if booking.location_kind != "in_person" and (
            who.host is None or who.host.id not in booking.host_ids
        ):
            continue
        await closures.propose_reschedule(session, closure, booking)
        await queue_message(session, booking, "guest_closure_proposal", "guest", channel="sms")
        sent += 1
        _ = et
    return {"proposed": sent, "skipped": len(wanted) - sent}


_ = (PlainTextResponse, ZERO, Booking)
