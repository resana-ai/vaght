"""Cursor pagination (README §7).

``?limit=`` (default 20, max 100) and ``?cursor=`` → ``{"items": [...], "next_cursor": ...}``.
"""

import base64
import binascii
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from vaght_api.domain.calendar import plausible
from vaght_api.errors import Problem
from vaght_api.textguard import unstorable


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


def encode_cursor(created_at: datetime, row_id: str) -> str:
    raw = json.dumps([created_at.isoformat(), row_id]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        created_at, row_id = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        at, row_id = datetime.fromisoformat(created_at), str(row_id)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise Problem(400, "invalid-cursor", "Invalid cursor") from exc
    # only what a page of this API could have ended on, not a time or id PostgreSQL rejects
    if at.tzinfo is None or not plausible(at) or unstorable(row_id):
        raise Problem(400, "invalid-cursor", "Invalid cursor")
    return at, row_id


Limit = Annotated[int, Query(ge=1, le=100, description="Page size (default 20, max 100)")]
Cursor = Annotated[
    str | None, Query(description="Opaque cursor from the previous page's next_cursor")
]


async def paginate[M](
    session: AsyncSession,
    stmt: Select[M],
    *,
    created_at: InstrumentedAttribute[datetime],
    id_: InstrumentedAttribute[str],
    limit: int,
    cursor: str | None,
) -> tuple[Sequence[M], str | None]:
    """Keyset pagination, newest first, stable under concurrent inserts."""
    if cursor:
        at, row_id = decode_cursor(cursor)
        stmt = stmt.where(or_(created_at < at, and_(created_at == at, id_ < row_id)))
    rows = list(
        (await session.scalars(stmt.order_by(created_at.desc(), id_.desc()).limit(limit + 1))).all()
    )
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last: Any = rows[-1]
        next_cursor = encode_cursor(getattr(last, created_at.key), getattr(last, id_.key))
    return rows, next_cursor


def encode_keyset(value: str, row_id: str) -> str:
    raw = json.dumps([value, row_id]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_keyset(cursor: str) -> tuple[str, str]:
    try:
        value, row_id = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        value, row_id = str(value), str(row_id)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise Problem(400, "invalid-cursor", "Invalid cursor") from exc
    if unstorable(value) or unstorable(row_id):
        raise Problem(400, "invalid-cursor", "Invalid cursor")
    return value, row_id


async def paginate_ascending[M](
    session: AsyncSession,
    stmt: Select[M],
    *,
    key: InstrumentedAttribute[str],
    id_: InstrumentedAttribute[str],
    limit: int,
    cursor: str | None,
) -> tuple[Sequence[M], str | None]:
    """Keyset pagination on a string sort key, ascending (e.g. the declared ``order_key``)."""
    if cursor:
        value, row_id = decode_keyset(cursor)
        stmt = stmt.where(or_(key > value, and_(key == value, id_ > row_id)))
    rows = list((await session.scalars(stmt.order_by(key, id_).limit(limit + 1))).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last: Any = rows[-1]
        next_cursor = encode_keyset(getattr(last, key.key), getattr(last, id_.key))
    return rows, next_cursor
