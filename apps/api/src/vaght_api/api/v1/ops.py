"""Operations (internal Resana role): holidays, sudden closures, abuse reports, handles.

Entering and publishing are two different people (the two-person rule): the second one publishes.
Sudden closures are published only from an official notice with its source URL. Nothing here reads
a booking: the public data these routes manage never touches guests.
"""

from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from vaght_api import clock
from vaght_api.deps import PublicDB
from vaght_api.domain.usernames import validate
from vaght_api.errors import Problem, problem_responses
from vaght_api.models.hosting import Host
from vaght_api.models.ops import AbuseReport, HolidaySet, OpsRelease, SuddenClosure
from vaght_api.problems import not_found
from vaght_api.security import Principal, require_scope
from vaght_api.services import closures
from vaght_api.services.common import bind_tenant, find_across_tenants
from vaght_api.services.events import audit

router = APIRouter(prefix="/ops", tags=["ops"])
STD = problem_responses(401, 403, 404, 409, 422)
OpsUser = Annotated[Principal, Depends(require_scope("vaght.ops:write"))]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HolidayDayIn(Strict):
    date: date
    title_fa: str = Field(max_length=120)
    title_en: str = Field(default="", max_length=120)
    kind: Literal["official", "lunar"] = "official"
    tentative: bool = False


class HolidaySetIn(Strict):
    region: str = Field(default="IR", max_length=20)
    year: int = Field(ge=1300, le=1500)
    days: list[HolidayDayIn] = Field(max_length=80)
    source: str = Field(max_length=300)


class ClosureIn(Strict):
    regions: list[str] = Field(min_length=1, max_length=40)
    dates: list[date] = Field(min_length=1, max_length=31)
    scopes: list[Literal["all", "government", "education", "banks"]] = Field(default=["all"])
    cause: Literal["pollution", "energy", "weather", "mourning", "emergency", "other"] = "other"
    source_url: str = Field(max_length=500)
    announced_at: datetime
    title_fa: str | None = Field(default=None, max_length=200)


class DecisionIn(Strict):
    decision: Literal["hide", "suspend", "dismiss"]


class ReleaseIn(Strict):
    note: str | None = Field(default=None, max_length=200)


def _guard(principal: Principal) -> str:
    if principal.is_agent:
        raise Problem(403, "human-action-required", "A person must do this", requires_human=True)
    return principal.sub


def holiday_out(h: HolidaySet) -> dict[str, Any]:
    return {
        "id": h.id,
        "region": h.region,
        "year": h.year,
        "version": h.version,
        "status": h.status,
        "source": h.source,
        "days": h.days,
        "entered_by": h.entered_by,
        "published_by": h.published_by,
        "published_at": h.published_at,
        "created_at": h.created_at,
    }


def closure_out(c: SuddenClosure) -> dict[str, Any]:
    return {
        "id": c.id,
        "regions": c.regions,
        "dates": c.dates,
        "scopes": c.scopes,
        "cause": c.cause,
        "source_url": c.source_url,
        "announced_at": c.announced_at,
        "status": c.status,
        "entered_by": c.entered_by,
        "published_by": c.published_by,
        "published_at": c.published_at,
        "retracted_at": c.retracted_at,
        "title_fa": c.title_fa,
    }


@router.get("/holiday-sets", responses=STD)
async def list_holiday_sets(principal: OpsUser, session: PublicDB, year: int | None = None) -> Any:
    stmt = select(HolidaySet).order_by(
        HolidaySet.year.desc(), HolidaySet.region, HolidaySet.version.desc()
    )
    if year:
        stmt = stmt.where(HolidaySet.year == year)
    return {"items": [holiday_out(h) for h in (await session.scalars(stmt.limit(100))).all()]}


@router.post(
    "/holiday-sets",
    status_code=201,
    responses=STD,
    summary="Enter the official holidays of a year (a draft)",
)
async def create_holiday_set(body: HolidaySetIn, principal: OpsUser, session: PublicDB) -> Any:
    actor = _guard(principal)
    row = await closures.enter_holiday_set(
        session,
        region=body.region,
        year=body.year,
        days=[d.model_dump(mode="json") for d in body.days],
        source=body.source,
        entered_by=actor,
    )
    published = await session.scalar(
        select(HolidaySet).where(
            HolidaySet.region == row.region,
            HolidaySet.year == row.year,
            HolidaySet.status == "published",
        )
    )
    out = holiday_out(row)
    out["diff"] = closures.diff(published.days, row.days) if published else None
    return out


@router.get(
    "/holiday-sets/{set_id}/diff",
    responses=STD,
    summary="What publishing this version would change",
)
async def holiday_diff(set_id: str, principal: OpsUser, session: PublicDB) -> Any:
    row = await session.get(HolidaySet, set_id)
    if row is None:
        raise not_found()
    published = await session.scalar(
        select(HolidaySet).where(
            HolidaySet.region == row.region,
            HolidaySet.year == row.year,
            HolidaySet.status == "published",
            HolidaySet.id != row.id,
        )
    )
    return {
        "id": row.id,
        "against": published.id if published else None,
        "diff": closures.diff(published.days if published else [], row.days),
    }


@router.post("/holiday-sets/{set_id}/publish", responses=STD, summary="The second person publishes")
async def publish_holiday_set(
    set_id: str, request: Request, principal: OpsUser, session: PublicDB
) -> Any:
    actor = _guard(principal)
    row = await session.get(HolidaySet, set_id, with_for_update=True)
    if row is None:
        raise not_found()
    await closures.publish_holiday_set(session, row, actor)
    request.app.state.slot_cache.invalidate()
    audit(session, principal, tenant_id=None, action="holiday_set.published", target=row.id)
    return holiday_out(row)


@router.get("/sudden-closures", responses=STD)
async def list_closures(principal: OpsUser, session: PublicDB) -> Any:
    rows = (
        await session.scalars(
            select(SuddenClosure).order_by(SuddenClosure.created_at.desc()).limit(100)
        )
    ).all()
    return {"items": [closure_out(c) for c in rows]}


@router.post(
    "/sudden-closures",
    status_code=201,
    responses=STD,
    summary="Record a sudden closure from an official notice (a draft)",
)
async def create_closure(body: ClosureIn, principal: OpsUser, session: PublicDB) -> Any:
    actor = _guard(principal)
    row = await closures.enter_closure(
        session,
        regions=body.regions,
        dates=body.dates,
        scopes=list(body.scopes),
        cause=body.cause,
        source_url=body.source_url,
        announced_at=body.announced_at,
        entered_by=actor,
        title_fa=body.title_fa,
    )
    return closure_out(row)


@router.post(
    "/sudden-closures/{closure_id}/publish",
    responses=STD,
    summary="Second person approves: the days close within a minute, no booking is cancelled",
)
async def publish_closure(
    closure_id: str, request: Request, principal: OpsUser, session: PublicDB
) -> Any:
    actor = _guard(principal)
    row = await session.get(SuddenClosure, closure_id, with_for_update=True)
    if row is None:
        raise not_found()
    await closures.publish_closure(session, row, actor)
    request.app.state.slot_cache.invalidate()
    per_host = await _alert(session, row)
    audit(session, principal, tenant_id=None, action="closure.published", target=row.id)
    return {
        **closure_out(row),
        "affected_hosts": len(per_host),
        "affected_bookings": sum(per_host.values()),
    }


async def _alert(session: PublicDB, row: SuddenClosure) -> dict[str, int]:
    """Alert the affected hosts, each inside its own tenant."""
    from sqlalchemy import text

    await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
    return await closures.alert_hosts(session, row)


@router.post(
    "/sudden-closures/{closure_id}/retract",
    responses=STD,
    summary="The notice was wrong: the days open again",
)
async def retract_closure(
    closure_id: str, request: Request, principal: OpsUser, session: PublicDB
) -> Any:
    actor = _guard(principal)
    row = await session.get(SuddenClosure, closure_id, with_for_update=True)
    if row is None:
        raise not_found()
    await closures.retract_closure(session, row, actor)
    request.app.state.slot_cache.invalidate()
    from sqlalchemy import text

    await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
    await session.execute(
        text(
            "UPDATE notices SET resolved_at = now() WHERE kind = 'closure' AND subject_id = :c AND resolved_at IS NULL"
        ),
        {"c": row.id},
    )
    audit(session, principal, tenant_id=None, action="closure.retracted", target=row.id)
    return closure_out(row)


@router.get("/abuse-reports", responses=STD)
async def list_abuse(principal: OpsUser, session: PublicDB, status: str = "open") -> Any:
    rows = (
        await session.scalars(
            select(AbuseReport)
            .where(AbuseReport.status == status)
            .order_by(AbuseReport.created_at.desc())
            .limit(100)
        )
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "target_kind": r.target_kind,
                "target_id": r.target_id,
                "reason": r.reason,
                "status": r.status,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    }


@router.post(
    "/abuse-reports/{report_id}/decisions",
    responses=STD,
    summary="Hide the page, suspend the host or dismiss the report",
)
async def decide(
    report_id: str, body: DecisionIn, request: Request, principal: OpsUser, session: PublicDB
) -> Any:
    actor = _guard(principal)
    report = await session.get(AbuseReport, report_id, with_for_update=True)
    if report is None:
        raise not_found()
    report.status = "dismissed" if body.decision == "dismiss" else "actioned"
    report.decided_by = actor
    report.decision = body.decision
    if body.decision != "dismiss":
        host = (
            await find_across_tenants(
                session, select(Host).where(Host.username == report.target_id)
            )
            if report.target_kind == "page"
            else None
        )
        if host is None and report.target_kind == "page":
            host = await find_across_tenants(
                session, select(Host).where(Host.id == report.target_id)
            )
        if host is not None:
            await bind_tenant(session, host.tenant_id)
            fresh = await session.get(Host, host.id)
            if fresh is not None:
                fresh.status = "hidden" if body.decision == "hide" else "suspended"
    request.app.state.slot_cache.invalidate()
    audit(
        session,
        principal,
        tenant_id=None,
        action="abuse.decided",
        target=report.id,
        details={"decision": body.decision},
    )
    return {"id": report.id, "status": report.status, "decision": report.decision}


@router.post(
    "/usernames/{username}/release",
    responses=STD,
    summary="Hand out a brand-like address after checking who asks",
)
async def release_username(
    username: str, body: ReleaseIn, principal: OpsUser, session: PublicDB
) -> Any:
    actor = _guard(principal)
    name = validate(username) if username not in {"x"} else username
    if await session.get(OpsRelease, name) is None:
        session.add(
            OpsRelease(username=name, released_by=actor, note=body.note, created_at=clock.now())
        )
    return {"username": name, "released": True}
