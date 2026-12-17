"""Search, sorting and the count of a list, done in the database over the whole stock.

A list page that filters only the rows it already loaded hides everything behind its last row. Every
searchable list goes through :func:`contains` and :func:`listing`, so that a record on the last page is
found, the number of hits is right, and the pages, the API and the assistant give the same answer.
"""

import base64
import binascii
import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Select,
    String,
    and_,
    func,
    literal_column,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.errors import Problem
from vaght_api.pagination import Page

# Letters that people type in more than one way, then everything that does not count: half-space and other
# zero-width marks, tatweel, vowel signs and white space. PostgreSQL's translate() drops what has no partner.
_LETTERS = {
    "آ": "ا",
    "أ": "ا",
    "إ": "ا",
    "ٱ": "ا",
    "ي": "ی",
    "ى": "ی",
    "ے": "ی",
    "ئ": "ی",
    "ك": "ک",
    "ۀ": "ه",
    "ة": "ه",
    "ؤ": "و",
}
_DIGITS = dict(zip("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789", strict=True))
_PAIRS = _LETTERS | _DIGITS
_DROPPED = "\u200c\u200b\u200d\u200e\u200f\u2060\ufeff\u0640\u00a0 \t\r\n" + "".join(
    map(chr, range(0x64B, 0x660))
)
# Match the Persian marks ignored by Core, including superscript alef.
_DROPPED += "\u0670" + "".join(map(chr, range(0x6D6, 0x6EE)))
_FROM, _TO = "".join(_PAIRS) + _DROPPED, "".join(_PAIRS.values())
_TABLE = str.maketrans(_FROM[: len(_TO)], _TO, _DROPPED)


class Counted[T](Page[T]):
    total: int  # hits over every page, not the rows of this one


def fold(text: str) -> str:
    """One spelling for all: «نرم‌افزار ۲» == «نرم افزار 2», «آرش» == «ارش», "React" == "react"."""
    plain = unicodedata.normalize("NFKC", text).translate(_TABLE).lower()
    return "".join(ch for ch in plain if ch.isprintable())


def folded(*columns: Any) -> ColumnElement[str]:
    """The same spelling on the database's side."""
    # Stored text can contain presentation forms or full-width letters copied from a CV.
    normal = func.normalize(func.concat_ws("|", *columns), literal_column("NFKC"))
    plain = func.translate(normal, _FROM, _TO)
    return func.lower(
        plain, type_=String
    )  # the type lets a cursor of a list sorted by text be read


def contains(text: str | None, *columns: Any) -> list[ColumnElement[bool]]:
    """Every word of ``text`` occurs, whole or in part, in one of the columns."""
    words = [w for w in (fold(word) for word in (text or "").split()) if w]
    haystack = folded(*columns)
    return [haystack.contains(word, autoescape=True) for word in words]


@dataclass(frozen=True)
class Listed[M]:
    rows: Sequence[M]
    next_cursor: str | None
    total: int


async def count(session: AsyncSession, stmt: Select[Any]) -> int:
    return (
        await session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    )


async def listing[M](
    session: AsyncSession,
    stmt: Select[M],
    *,
    sorts: dict[str, Any],
    sort: str,
    id_: Any,
    limit: int,
    cursor: str | None,
) -> Listed[M]:
    """One page in the wished order. ``sorts`` maps a name to a column that is never null; a leading
    ``-`` in ``sort`` turns the order round. Keyset paging: stable while records are added."""
    name = sort.removeprefix("-")
    key, down = sorts[name], sort.startswith("-")
    total = await count(session, stmt)
    paged = stmt.add_columns(key.label("sort_key"), id_.label("sort_id"))
    if cursor:
        value, row_id = _decode(cursor, sort, key)
        beyond = key < value if down else key > value
        paged = paged.where(or_(beyond, and_(key == value, id_ < row_id if down else id_ > row_id)))
    order = (key.desc(), id_.desc()) if down else (key, id_)
    found = (await session.execute(paged.order_by(*order).limit(limit + 1))).all()
    more = len(found) > limit
    rows = found[:limit]
    after = _encode(sort, rows[-1][1], rows[-1][2]) if more else None
    return Listed([row[0] for row in rows], after, total)


def _encode(sort: str, value: Any, row_id: str) -> str:
    plain = value.isoformat() if isinstance(value, datetime) else value
    return base64.urlsafe_b64encode(json.dumps([sort, plain, row_id]).encode()).decode().rstrip("=")


def _decode(cursor: str, sort: str, key: Any) -> tuple[Any, str]:
    """Only what a page of this very list could have ended on, never a value PostgreSQL rejects."""
    kind = key.type.python_type
    try:
        made_for, value, row_id = json.loads(
            base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        )
        if kind is datetime:
            value = datetime.fromisoformat(value)
        good = (
            made_for == sort
            and type(value) is kind
            and isinstance(row_id, str)
            and row_id.isprintable()
        )
        if kind is str:
            good = good and "\x00" not in value.encode().decode()
        elif kind is int:
            good = good and abs(value) < (1 << 63 if isinstance(key.type, BigInteger) else 1 << 31)
        elif kind is datetime:
            good = good and value.tzinfo is not None and 1900 < value.year < 2200
    except (ValueError, TypeError, AttributeError, binascii.Error) as exc:
        raise Problem(400, "invalid-cursor", "Invalid cursor") from exc
    if not good:
        raise Problem(400, "invalid-cursor", "Invalid cursor")
    return value, row_id
