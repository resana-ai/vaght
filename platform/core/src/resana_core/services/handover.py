"""What one product hands to another: hire records, document hand-offs and labour-law packs.

* A hiring product (Kadr, Fori, Niroo) records a hire with ``PUT /hires/{ref_id}``; the record is
  sealed and kept for ``CORE_HIRE_RECORD_DAYS``. An onboarding product (Pazira) reads it with
  ``GET /products/{product}/hires/{ref_id}`` only under a live grant for the reading product.
* A hand-off moves a file a person owns from one product to another product's import page.
* Labour-law packs are reference figures staff publish from the admin page or the staff API.
"""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import seal, unseal
from resana_core.errors import ProblemError, forbidden, invalid, not_found
from resana_core.kit.ids import new_id
from resana_core.kit.jalali import gregorian_to_jalali
from resana_core.models import (
    Grant,
    Handoff,
    HireRecord,
    LaborLawPack,
    Product,
    StoredFile,
    User,
)
from resana_core.runtime import Runtime
from resana_core.services import installs

HIRE_FIELDS = (
    "name",
    "mobile",
    "email",
    "position_title",
    "start_date",
    "resana_user_id",
    "consent_grant_id",
    "department",
    "employment_type",
)


async def put_hire(
    session: AsyncSession,
    rt: Runtime,
    *,
    product: str,
    org_id: str,
    ref_id: str,
    data: dict[str, Any],
) -> HireRecord:
    record = {k: data.get(k) for k in HIRE_FIELDS if data.get(k) not in (None, "")}
    if not record.get("name"):
        raise invalid("a hire needs the person's name", field="name")
    user_id = str(record.get("resana_user_id") or "").removeprefix("user:") or None
    if user_id and await session.get(User, user_id) is None:
        raise not_found("user")
    now = datetime.now(UTC)
    row = await session.get(HireRecord, (product, ref_id))
    if row is None:
        row = HireRecord(product=product, ref_id=ref_id, org_id=org_id, created_at=now)
        session.add(row)
    elif row.org_id != org_id:
        raise not_found("hire")
    row.user_id = user_id
    row.data_sealed = seal(json.dumps(record), purpose="hire", context=f"{product}:{ref_id}")
    row.expires_at = now + timedelta(days=rt.settings.hire_record_days)
    await session.flush()
    await outbox.emit(
        session,
        "core.hire.recorded",
        key=f"{product}:{ref_id}",
        org_id=org_id,
        data={"product": product, "ref_id": ref_id, "org_id": org_id, "user_id": user_id},
    )
    return row


async def read_hire(
    session: AsyncSession, *, source: str, ref_id: str, org_id: str, reader: str
) -> dict[str, Any]:
    row = await session.get(HireRecord, (source, ref_id))
    if row is None or row.org_id != org_id or row.expires_at < datetime.now(UTC):
        raise not_found("hire")
    record: dict[str, Any] = json.loads(
        unseal(row.data_sealed, purpose="hire", context=f"{source}:{ref_id}")
    )
    grant_id = str(record.get("consent_grant_id") or "")
    ref = f"hire:{source}:{ref_id}"
    who = [Grant.resource == ref, Grant.subject_ref == ref]
    if grant_id:
        who.append(Grant.id == grant_id)
    if row.user_id:
        who.append(Grant.user_id == row.user_id)
    grant = await session.scalar(
        select(Grant)
        .where(
            Grant.org_id == org_id,
            Grant.revoked_at.is_(None),
            or_(Grant.product == reader, Grant.purpose.startswith(f"{reader}.")),
            or_(*who),
        )
        .order_by(Grant.created_at.desc())
        .limit(1)
    )
    if grant is None:
        raise ProblemError(
            403,
            "consent_required",
            f"{reader} needs the person's consent (a grant for {reader}) to read this hire",
        )
    return {
        "product": source,
        "ref_id": ref_id,
        **{k: record.get(k) for k in HIRE_FIELDS},
        "resana_user_id": row.user_id,
        "consent_grant_id": grant.id,
    }


async def active_products(session: AsyncSession, org_id: str | None) -> set[str]:
    """The products the org uses: those installed for it."""
    return await installs.products_of(session, org_id)


async def start_handoff(
    session: AsyncSession,
    rt: Runtime,
    *,
    from_product: str,
    to_product: str,
    user_id: str,
    file_id: str,
    purpose: str,
) -> tuple[Handoff, str]:
    target = await session.get(Product, to_product)
    if target is None:
        raise not_found("product")
    stored = await session.get(StoredFile, file_id)
    if stored is None or stored.deleted_at is not None:
        raise not_found("file")
    owner = stored.owner_user_id
    if (
        owner not in (None, user_id)
        or stored.product not in (from_product, "core")
        or (stored.product == "core" and owner != user_id)
    ):
        raise not_found("file")
    now = datetime.now(UTC)
    handoff = Handoff(
        id=new_id("hof"),
        from_product=from_product,
        to_product=to_product,
        user_id=user_id.removeprefix("user:"),
        file_id=file_id,
        purpose=purpose[:60],
        status="pending",
        created_at=now,
        expires_at=now + timedelta(hours=rt.settings.handoff_hours),
    )
    session.add(handoff)
    await session.flush()
    manifest = target.manifest or {}
    template = str(manifest.get("handoff_url") or rt.settings.handoff_url_template)
    public = str(manifest.get("public_url") or target.app_url or rt.settings.public_url)
    url = template.format(public_url=public.rstrip("/"), id=handoff.id, purpose=handoff.purpose)
    await outbox.emit(
        session,
        "core.handoff.created",
        key=handoff.id,
        data={
            "handoff_id": handoff.id,
            "from_product": from_product,
            "to_product": to_product,
            "user_id": handoff.user_id,
            "purpose": handoff.purpose,
        },
    )
    return handoff, url


async def claim_handoff(
    session: AsyncSession, rt: Runtime, *, handoff_id: str, product: str, user_id: str | None
) -> dict[str, Any]:
    from resana_core.services import files

    handoff = await session.get(Handoff, handoff_id, with_for_update=True)
    if handoff is None or handoff.to_product != product:
        raise not_found("hand-off")
    if user_id and handoff.user_id != user_id:
        raise not_found("hand-off")
    if handoff.expires_at < datetime.now(UTC):
        handoff.status = "expired"
        raise ProblemError(410, "expired", "the hand-off has expired")
    if handoff.status == "pending":
        handoff.status = "claimed"
        handoff.claimed_at = datetime.now(UTC)
    return {
        "id": handoff.id,
        "handoff_id": handoff.id,
        "from_product": handoff.from_product,
        "to_product": handoff.to_product,
        "user_id": handoff.user_id,
        "file_id": handoff.file_id,
        "purpose": handoff.purpose,
        "status": handoff.status,
        "file_url": files.signed_url(rt, handoff.file_id, rt.settings.handoff_file_url_seconds),
        "expires_at": handoff.expires_at.isoformat(),
    }


def pack_version(rt: Runtime, pack: LaborLawPack) -> str:
    return f"{rt.settings.reference_region.lower()}-{pack.year}-r{pack.revision}"


def pack_view(rt: Runtime, pack: LaborLawPack) -> dict[str, Any]:
    return {
        "version": pack_version(rt, pack),
        "year": pack.year,
        "revision": pack.revision,
        "effective_from": pack.effective_from.isoformat(),
        "released_at": pack.released_at.isoformat(),
        "source_ref": pack.source_ref,
        "reviewed_by": pack.reviewed_by,
        "values": pack.values,
    }


async def packs(
    session: AsyncSession, *, year: int | None, as_of: date | None
) -> list[LaborLawPack]:
    query = select(LaborLawPack)
    if year is not None:
        query = query.where(LaborLawPack.year == year)
    if as_of is not None:
        query = query.where(LaborLawPack.effective_from <= as_of)
    query = query.order_by(
        LaborLawPack.effective_from.desc(), LaborLawPack.year.desc(), LaborLawPack.revision.desc()
    )
    return list((await session.scalars(query)).all())


async def pack_by_version(session: AsyncSession, rt: Runtime, version: str) -> LaborLawPack:
    prefix = f"{rt.settings.reference_region.lower()}-"
    try:
        year_raw, revision_raw = version.removeprefix(prefix).split("-r", 1)
        key = (int(year_raw), int(revision_raw))
    except ValueError as exc:
        raise not_found("labour-law pack") from exc
    pack = await session.get(LaborLawPack, key)
    if pack is None:
        raise not_found("labour-law pack")
    return pack


async def publish_pack(
    session: AsyncSession,
    rt: Runtime,
    *,
    staff: User,
    year: int,
    effective_from: date,
    source_ref: str,
    reviewed_by: str,
    values: dict[str, Any],
) -> LaborLawPack:
    """A new revision for the Jalali ``year``; earlier revisions stay readable by version."""
    if not staff.is_staff:
        raise forbidden("only Resana staff publish reference data")
    if not source_ref.strip() or not reviewed_by.strip():
        raise invalid("name the official source and the reviewer", field="source_ref")
    clean: dict[str, float | int] = {}
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise invalid(f"{key} must be a number", field="values")
        clean[str(key)] = value
    if not clean:
        raise invalid("a pack needs its figures", field="values")
    if gregorian_to_jalali(effective_from).year != year:
        raise invalid("effective_from must fall in the pack's Jalali year", field="effective_from")
    latest = await session.scalar(
        select(LaborLawPack.revision)
        .where(LaborLawPack.year == year)
        .order_by(LaborLawPack.revision.desc())
        .limit(1)
    )
    now = datetime.now(UTC)
    pack = LaborLawPack(
        year=year,
        revision=(latest or 0) + 1,
        values=clean,
        source_ref=source_ref.strip()[:500],
        reviewed_by=reviewed_by.strip()[:160],
        effective_from=effective_from,
        published_by=staff.id,
        released_at=now,
        created_at=now,
    )
    session.add(pack)
    await session.flush()
    await outbox.emit(
        session,
        "core.reference.released",
        key=f"labor_law:{year}",
        data={"kind": "labor_law", "version": pack_version(rt, pack), "year": year},
    )
    return pack
