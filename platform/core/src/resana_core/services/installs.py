"""Installed products: which products an organization uses.

A product's service token may act in an org (``X-Resana-Org``, ``org_id``, ``tenant``) only while
the product is installed there; :func:`resana_core.deps.org_scope` refuses it otherwise with 403
``org_not_installed``. Installs come from creating the org through one of the product's clients,
from an owner or admin (``PUT /platform/v1/orgs/{org_id}/products/{product}``), from a checkout
and from a staff plan change. Uninstalling takes effect on the product's next call.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.errors import not_found
from resana_core.models import OrgProduct, Product
from resana_core.services import marketplace

# how a product came to be installed; ``subscription`` marks the installs migration 0013 kept
SOURCES = ("org_created", "owner", "checkout", "plan_change", "subscription")


async def installed(session: AsyncSession, org_id: str, product: str) -> bool:
    return (
        await session.scalar(
            select(OrgProduct.product).where(
                OrgProduct.org_id == org_id, OrgProduct.product == product
            )
        )
        is not None
    )


async def installs(session: AsyncSession, org_id: str) -> list[OrgProduct]:
    return list(
        (
            await session.scalars(
                select(OrgProduct)
                .where(OrgProduct.org_id == org_id)
                .order_by(OrgProduct.installed_at, OrgProduct.product)
            )
        ).all()
    )


async def products_of(session: AsyncSession, org_id: str | None) -> set[str]:
    if not org_id:
        return set()
    return {row.product for row in await installs(session, org_id)}


def view(row: OrgProduct) -> dict[str, Any]:
    return {
        "org_id": row.org_id,
        "product": row.product,
        "installed_at": row.installed_at.isoformat(),
        "installed_by": row.installed_by,
        "source": row.source,
    }


async def install(
    session: AsyncSession,
    *,
    org_id: str,
    product: str,
    actor: dict[str, Any],
    source: str,
) -> tuple[OrgProduct, bool]:
    """Install ``product`` for the org (idempotent). Answers the row and whether it is new; a new
    install emits ``core.product.installed`` and is written to the org's audit trail."""
    if await session.get(Product, product) is None:
        raise not_found("product")
    added = await session.scalar(
        insert(OrgProduct)
        .values(
            org_id=org_id,
            product=product,
            installed_at=datetime.now(UTC),
            installed_by=str(actor.get("id") or "") or None,
            source=source,
        )
        .on_conflict_do_nothing()
        .returning(OrgProduct.product)
    )
    row = await session.get(OrgProduct, (org_id, product), populate_existing=True)
    if row is None:
        raise not_found("product")
    if added is None:
        return row, False
    await outbox.emit(
        session,
        "core.product.installed",
        key=f"{org_id}:{product}",
        org_id=org_id,
        data={"org_id": org_id, "product": product, "source": source},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor=actor,
        action="product.installed",
        subject=product,
        meta={"source": source},
    )
    return row, True


async def uninstall(
    session: AsyncSession, *, org_id: str, product: str, actor: dict[str, Any]
) -> bool:
    """Uninstall ``product``: its service tokens are refused in the org from their next call,
    and its jobs there that are published or paused close (``core.job.closed``, reason
    ``product_uninstalled``) in the same transaction. Installing it again reopens none of them.
    Answers whether it was installed; that emits ``core.product.uninstalled`` and is audited."""
    removed = await session.scalar(
        delete(OrgProduct)
        .where(OrgProduct.org_id == org_id, OrgProduct.product == product)
        .returning(OrgProduct.product)
    )
    if removed is None:
        return False
    jobs_closed = await marketplace.close_product_jobs(session, org_id=org_id, product=product)
    await outbox.emit(
        session,
        "core.product.uninstalled",
        key=f"{org_id}:{product}",
        org_id=org_id,
        data={"org_id": org_id, "product": product},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor=actor,
        action="product.uninstalled",
        subject=product,
        meta={"jobs_closed": jobs_closed},
    )
    return True
