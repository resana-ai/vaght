from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox, registry
from resana_core.errors import forbidden, invalid
from resana_core.models import Product
from resana_core.settings import Settings


async def register(
    session: AsyncSession,
    settings: Settings,
    *,
    product_id: str,
    client_product: str | None,
    manifest: dict[str, Any],
) -> Product:
    """A product refreshes its own registry entry (scopes, plans, limits, events, tools)."""
    if client_product != product_id:
        raise forbidden("a product can only register its own manifest")
    current = await session.get(Product, product_id)
    try:
        spec = registry.from_legacy(product_id, manifest, current)
    except registry.ManifestError as exc:
        raise invalid(str(exc)) from exc
    if current is not None and current.manifest:
        # OIDC clients, MCP endpoint and URLs stay as the operator configured them
        stored = registry.parse_manifest(current.manifest)
        spec = spec.model_copy(
            update={
                "oidc_clients": stored.oidc_clients,
                "mcp": spec.mcp or stored.mcp,
                "api_url": stored.api_url or spec.api_url,
                "public_url": spec.public_url or stored.public_url,
            }
        )
    before = current.manifest_digest if current is not None else None
    product = await registry.apply(session, spec, settings, source="api", sync_clients=False)
    if before != product.manifest_digest:
        await outbox.emit(
            session,
            "core.product.registered",
            key=product.id,
            data={"product": product.id, "digest": product.manifest_digest},
        )
    return product


async def catalog(session: AsyncSession) -> list[Product]:
    return list((await session.scalars(select(Product).order_by(Product.id))).all())


def view(product: Product) -> dict[str, Any]:
    return {
        "id": product.id,
        "name": {"fa": product.name_fa, "en": product.name_en},
        "summary": product.summary or None,
        "app_url": product.app_url,
        "public_url": product.app_url,
        "mcp": {"url": product.mcp.get("url"), "audience": product.mcp.get("audience")}
        if product.mcp
        else None,
        "scopes": [s["name"] for s in product.scopes],
        "events": {
            "publishes": list((product.events or {}).get("publishes") or product.webhook_events),
            "consumes": list((product.events or {}).get("consumes") or []),
        },
        "tools": dict(product.tools or {}),
    }
