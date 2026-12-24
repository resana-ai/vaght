"""Calls between products and Core's shared records: hires, hand-offs, reference packs,
applications from other products, product roles, staff plan changes, checkout sessions and the
public job search."""

from datetime import date
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from resana_core import audit
from resana_core.deps import (
    Authed,
    Caller,
    Db,
    IdemHeader,
    OrgHint,
    Rt,
    ServiceCaller,
    UserCaller,
    idempotent,
    org_scope,
)
from resana_core.errors import ProblemError, forbidden, invalid, not_found
from resana_core.models import (
    Grant,
    MarketJob,
    Membership,
    Org,
    Product,
    Relation,
    User,
)
from resana_core.services import billing, handover, installs, marketplace, orgs, products

router = APIRouter(prefix="/platform/v1", tags=["products"])


class HireIn(BaseModel):
    org_id: str | None = None
    name: str
    mobile: str | None = None
    email: str | None = None
    position_title: str | None = None
    start_date: date | None = None
    resana_user_id: str | None = None
    consent_grant_id: str | None = None
    department: str | None = None
    employment_type: str | None = None


class HandoffIn(BaseModel):
    user_id: str | None = None
    file_id: str
    purpose: str = Field(min_length=1, max_length=60)


class PackIn(BaseModel):
    year: int = Field(ge=1300, le=1600)
    effective_from: date
    source_ref: str = Field(min_length=3, max_length=500)
    reviewed_by: str = Field(min_length=2, max_length=160)
    values: dict[str, float | int]


class ApplicationIn(BaseModel):
    """Moaref hands a consented referral to the organization's application pipeline."""

    org_id: str | None = None
    job_id: str
    candidate_user_id: str
    grant_id: str
    source: str | None = None
    note: str | None = Field(default=None, max_length=2000)


class ProductRolesIn(BaseModel):
    product: str
    roles: list[str] = Field(max_length=20)


class SubscriptionIn(BaseModel):
    product: str
    plan_id: str
    period: str = "month"


class Amount(BaseModel):
    amount: int = Field(gt=0)
    currency: str = "IRR"


class CheckoutIn(BaseModel):
    """Niroo: a one-off purchase the product prices itself → ``{id, url}``."""

    product: str | None = None
    item: str = Field(min_length=1, max_length=80)
    amount: Amount | int
    org_id: str | None = None
    tenant: str | None = None
    return_url: str


@router.get("/products")
async def list_products(
    who: Authed, session: Db, org: OrgHint, status: str | None = None
) -> dict[str, Any]:
    """Every registered product, or with ``status=active`` those the organization uses."""
    items = await products.catalog(session)
    if status == "active":
        org_id = await org_scope(session, who, org)
        active = await handover.active_products(session, org_id)
        items = [p for p in items if p.id in active]
    elif status:
        raise invalid("status can only be active", field="status")
    return {"items": [products.view(p) for p in items]}


@router.put("/hires/{ref_id}")
async def put_hire(
    ref_id: str, body: HireIn, who: ServiceCaller, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, body.org_id or org)
    data = body.model_dump(mode="json", exclude={"org_id"})
    row = await handover.put_hire(
        session, rt, product=who.product or "", org_id=org_id, ref_id=ref_id[:80], data=data
    )
    return {"product": row.product, "ref_id": row.ref_id, "expires_at": row.expires_at.isoformat()}


@router.get("/products/{product}/hires/{ref_id}")
async def read_hire(
    product: str, ref_id: str, who: ServiceCaller, session: Db, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    return await handover.read_hire(
        session, source=product, ref_id=ref_id, org_id=org_id, reader=who.product or ""
    )


@router.post("/products/{product}/handoffs", status_code=201)
async def start_handoff(
    product: str, body: HandoffIn, who: Authed, session: Db, rt: Rt
) -> dict[str, Any]:
    """A person (or a product acting for them) sends a file to another product's import page."""
    if who.user is not None:
        user_id = who.user.id
    elif body.user_id:
        user_id = body.user_id.removeprefix("user:")
    else:
        raise invalid("name the person the hand-off is for", field="user_id")
    handoff, url = await handover.start_handoff(
        session,
        rt,
        from_product=who.product_or_core,
        to_product=product,
        user_id=user_id,
        file_id=body.file_id,
        purpose=body.purpose,
    )
    return {"handoff_id": handoff.id, "id": handoff.id, "redirect_url": url}


@router.get("/handoffs/{handoff_id}")
async def claim_handoff(handoff_id: str, who: Authed, session: Db, rt: Rt) -> dict[str, Any]:
    return await handover.claim_handoff(
        session,
        rt,
        handoff_id=handoff_id,
        product=who.product or "",
        user_id=who.user.id if who.user else None,
    )


@router.get("/reference/labor-law/packs")
async def labor_law_packs(
    who: Authed,
    session: Db,
    rt: Rt,
    year: Annotated[int | None, Query(ge=1300, le=1600)] = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Newest effective pack first; 404 when no pack is published for the question."""
    rows = await handover.packs(session, year=year, as_of=as_of)
    if not rows:
        raise not_found("labour-law pack")
    return {"items": [handover.pack_view(rt, p) for p in rows]}


@router.get("/reference/labor-law/packs/{version}")
async def labor_law_pack(version: str, who: Authed, session: Db, rt: Rt) -> dict[str, Any]:
    return handover.pack_view(rt, await handover.pack_by_version(session, rt, version))


@router.post("/reference/labor-law/packs", status_code=201)
async def publish_labor_law_pack(
    body: PackIn, who: UserCaller, session: Db, rt: Rt
) -> dict[str, Any]:
    pack = await handover.publish_pack(
        session,
        rt,
        staff=who.me,
        year=body.year,
        effective_from=body.effective_from,
        source_ref=body.source_ref,
        reviewed_by=body.reviewed_by,
        values=dict(body.values),
    )
    return handover.pack_view(rt, pack)


@router.post("/applications", status_code=201)
async def create_application(
    request: Request,
    body: ApplicationIn,
    who: ServiceCaller,
    session: Db,
    org: OrgHint,
    key: IdemHeader,
) -> JSONResponse:
    org_id = await org_scope(session, who, body.org_id or org)
    product = who.product or ""

    async def compute() -> dict[str, Any]:
        job = await session.get(MarketJob, body.job_id)
        if job is None or job.org_id != org_id:
            job = await session.scalar(
                select(MarketJob)
                .where(MarketJob.org_id == org_id, MarketJob.external_id == body.job_id)
                .limit(1)
            )
        if job is None:
            raise not_found("job")
        user = await session.get(User, body.candidate_user_id.removeprefix("user:"))
        if user is None or user.disabled_at is not None:
            raise not_found("candidate")
        grant = await session.get(Grant, body.grant_id)
        if (
            grant is None
            or grant.revoked_at is not None
            or grant.org_id != org_id
            or grant.user_id != user.id
            or grant.product != product
        ):
            raise ProblemError(403, "consent_required", "the candidate's grant is not valid")
        application = await marketplace.refer(
            session,
            job=job,
            user=user,
            grant=grant,
            source=(body.source or product)[:20],
            note=body.note,
        )
        return {
            "id": application.id,
            "application_id": application.id,
            "status": application.status,
        }

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"application:{product}:{org_id}",
        key=key,
        status_code=201,
        compute=compute,
    )


@router.put("/orgs/{org_id}/members/{user_id}/product-roles")
async def set_product_roles(
    org_id: str, user_id: str, body: ProductRolesIn, who: UserCaller, session: Db
) -> dict[str, Any]:
    """An owner or admin gives a member the product's own roles (manifest ``roles``)."""
    await org_scope(session, who, org_id)
    role = await orgs.role_of(session, org_id, who.me.id)
    if role not in ("owner", "admin"):
        raise forbidden("only an owner or admin can change roles")
    member = user_id.removeprefix("user:")
    if await session.get(Membership, (org_id, member)) is None:
        raise not_found("member")
    roles = await orgs.set_product_roles(
        session, org_id=org_id, user_id=member, product=body.product, roles=body.roles
    )
    await audit.record(
        session,
        org_id=org_id,
        product=body.product,
        actor=who.actor,
        action="member.product_roles_changed",
        subject=member,
        meta={"roles": roles},
    )
    return {"user_id": member, "product": body.product, "roles": roles}


@router.get("/orgs/{org_id}/members/{user_id}/product-roles")
async def get_product_roles(
    org_id: str, user_id: str, who: Authed, session: Db, product: str | None = None
) -> dict[str, Any]:
    await org_scope(session, who, org_id)
    wanted = product or who.product or ""
    meta = await session.get(Product, wanted)
    if meta is None or (who.user is None and wanted != who.product):
        # a product's service token reads its own product's roles only
        raise not_found("product")
    rows = await session.scalars(
        select(Relation.relation).where(
            Relation.org_id == org_id,
            Relation.subject == user_id.removeprefix("user:"),
            Relation.object == f"org:{org_id}",
            Relation.relation.in_(meta.roles),
        )
    )
    return {"user_id": user_id, "product": wanted, "roles": sorted(set(rows.all()))}


@router.get("/orgs/{org_id}/products")
async def org_products(org_id: str, who: Authed, session: Db) -> dict[str, Any]:
    """The products installed for the org. A product's service token may act in the org only
    while it is installed there."""
    await org_scope(session, who, org_id)
    return {"items": [installs.view(row) for row in await installs.installs(session, org_id)]}


async def _manager(session: Db, who: Caller, org_id: str) -> None:
    await org_scope(session, who, org_id)
    if who.kind != "user":
        raise forbidden("only a person installs or uninstalls products")
    await orgs.require_role(session, org_id, who.me.id, orgs.MANAGERS)


@router.put("/orgs/{org_id}/products/{product}")
async def install_product(org_id: str, product: str, who: UserCaller, session: Db) -> JSONResponse:
    """An owner or admin installs a product for the org (201, or 200 when it already was):
    ``core.product.installed`` and an audit entry."""
    await _manager(session, who, org_id)
    row, added = await installs.install(
        session, org_id=org_id, product=product, actor=who.actor, source="owner"
    )
    return JSONResponse(installs.view(row), status_code=201 if added else 200)


@router.delete("/orgs/{org_id}/products/{product}", status_code=204)
async def uninstall_product(org_id: str, product: str, who: UserCaller, session: Db) -> Response:
    """An owner or admin uninstalls a product: its service tokens are refused in the org from
    their next call (403 ``org_not_installed``); ``core.product.uninstalled`` and an audit entry."""
    await _manager(session, who, org_id)
    if not await installs.uninstall(session, org_id=org_id, product=product, actor=who.actor):
        raise not_found("installed product")
    return Response(status_code=204)


@router.post("/orgs/{org_id}/subscription")
async def staff_change_plan(
    org_id: str, body: SubscriptionIn, who: UserCaller, session: Db
) -> dict[str, Any]:
    """Resana staff move an organization to a plan (seeding through the public API)."""
    if not who.me.is_staff:
        raise forbidden("only Resana staff change plans directly")
    org = await session.get(Org, org_id)
    if org is None or org.deleted_at is not None:
        raise not_found("organization")
    await billing.change_plan(
        session,
        org_id=org_id,
        product=body.product,
        plan_id=body.plan_id,
        actor=who.actor,
        period=body.period,
    )
    return await billing.entitlements(session, org_id, body.product)


@router.post("/checkout-sessions", status_code=201)
async def checkout_session(
    request: Request,
    body: CheckoutIn,
    who: ServiceCaller,
    session: Db,
    rt: Rt,
    org: OrgHint,
    key: IdemHeader,
) -> JSONResponse:
    org_id = await org_scope(session, who, body.org_id or body.tenant or org)
    product = who.product or ""
    meta = await session.get(Product, product)
    allowed = {
        urlsplit(u).netloc
        for u in (
            meta.app_url if meta else None,
            (meta.manifest or {}).get("public_url") if meta else None,
        )
        if u
    }
    if urlsplit(body.return_url).netloc not in allowed:
        raise invalid("return_url must be on the product's own site", field="return_url")
    amount = body.amount.amount if isinstance(body.amount, Amount) else body.amount
    if isinstance(body.amount, Amount) and body.amount.currency.upper() not in ("IRR", "RIAL"):
        raise invalid("amounts are in Iranian rials", field="amount")

    async def compute() -> dict[str, Any]:
        payment = await billing.start_item_checkout(
            session,
            rt,
            org_id=org_id,
            product=product,
            item=body.item,
            amount_irr=amount,
            return_url=body.return_url,
            created_by=who.sub,
        )
        return {
            "id": payment.id,
            "checkout_session_id": payment.id,
            "url": billing.checkout_url(rt, payment),
            "status": payment.status,
        }

    return await idempotent(
        session,
        request=request,
        who=who,
        scope=f"checkout:{product}:{org_id}",
        key=key,
        status_code=201,
        compute=compute,
    )


@router.get("/search/jobs")
async def search_jobs(
    who: Authed,
    session: Db,
    q: str | None = None,
    city: str | None = None,
    remote: str | None = None,
    fields: str | None = None,
    page: Annotated[int, Query(ge=1, le=100)] = 1,
    per_page: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict[str, Any]:
    """Open jobs on the Resana marketplace; ``fields=salary`` adds the published salary range."""
    rows, total = await marketplace.search(
        session, q=q, city=city, remote=remote, page=page, per_page=per_page
    )
    wanted = {f.strip() for f in (fields or "").split(",") if f.strip()}
    items = []
    for job, org in rows:
        item: dict[str, Any] = {
            "id": job.id,
            "external_id": job.external_id,
            "product": job.product,
            "org_id": job.org_id,
            "org_name": org.name,
            "title": job.title,
            "title_en": job.title_en,
            "city": job.city,
            "remote_type": job.remote_type,
            "employment_type": job.employment_type,
            "seniority": job.seniority,
            "skills": job.skills,
        }
        if "salary" in wanted:
            item["salary_min"] = job.salary_min if job.salary_visible else None
            item["salary_max"] = job.salary_max if job.salary_visible else None
        items.append(item)
    return {"items": items, "total": total, "page": page, "per_page": per_page}
