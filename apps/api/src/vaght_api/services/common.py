"""Helpers shared by the use cases: rows by id with locks, tenant binding for public requests,
contact keys and field encryption."""

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import Select, text
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.db import Base
from vaght_api.problems import not_found
from vaght_api.settings import get_settings
from vaght_common.crypto import FieldCipher, contact_key


async def get[M: Base](
    session: AsyncSession, model: type[M], row_id: str, *, lock: bool = False
) -> M:
    """The row or 404; under RLS another organisation's row is simply not found."""
    row = await session.get(model, row_id, with_for_update=lock, populate_existing=lock)
    if row is None:
        raise not_found()
    return row


async def lock_hosts(session: AsyncSession, host_ids: Iterable[str]) -> None:
    """One writer at a time per host's calendar, until the transaction ends.

    Always taken in the same order: without it, two bookings of overlapping teams each hold one
    host and wait for the other, and PostgreSQL ends one of them with a deadlock error."""
    for host_id in sorted(set(host_ids)):
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"blocks:{host_id}"},
        )


async def bind_tenant(session: AsyncSession, tenant_id: str) -> None:
    """Scope the rest of this transaction to one organisation (RLS on, bypass off)."""
    await session.execute(
        text(
            "SELECT set_config('app.bypass_rls', 'off', true), "
            "set_config('app.tenant_id', :t, true)"
        ),
        {"t": tenant_id},
    )


async def find_across_tenants[M](session: AsyncSession, stmt: Select[M]) -> M | None:
    """Resolve a public handle (username, org slug, token hash, event type id) to its row,
    whichever tenant; the caller then binds the row's tenant with :func:`bind_tenant`."""
    await session.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
    try:
        found: M | None = (await session.scalars(stmt)).first()
        return found
    finally:
        await session.execute(text("SELECT set_config('app.bypass_rls', 'off', true)"))


def phone_key(tenant_id: str, e164: str) -> str:
    """Tenant-scoped HMAC of a phone number: open-booking limits and OTP limits, no plaintext."""
    return contact_key(get_settings().secret_bytes, tenant_id, e164)


def cipher() -> FieldCipher:
    return FieldCipher(get_settings().secret_bytes)


def ids(rows: Sequence[Any]) -> list[str]:
    return [str(r.id) for r in rows]


def seal(tenant_id: str, value: str | None) -> bytes | None:
    """Encrypt a personal value for storage (a guest's phone, e-mail or form answers)."""
    return cipher().encrypt(tenant_id, value).encode() if value else None


def unseal(tenant_id: str, value: bytes | None) -> str | None:
    if not value:
        return None
    return cipher().decrypt(tenant_id, bytes(value).decode())
