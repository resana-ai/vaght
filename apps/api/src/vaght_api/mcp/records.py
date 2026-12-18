"""``search_records``: this product's part of Resana's search over everything a company uses.

Each kind of record is found through the list route of its page, as the person who asks: the route
decides what they may see, searches the whole stock and counts it. A kind the person has no right or
the token no scope for is simply not there; only a fault of the server is an error, so that Core can say
that this product did not answer.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from itertools import zip_longest
from typing import Any

import httpx
from mcp.server.mcpserver import Context

from vaght_api import mcp as gateway
from vaght_api.domain.display import when_text
from vaght_api.errors import Problem
from vaght_api.listing import fold
from vaght_api.mcp import ToolDeps, ToolError, count_call
from vaght_api.mcp.actions import OURS
from vaght_api.security import CLEARED, principal_from_claims
from vaght_api.settings import get_settings


@dataclass(frozen=True)
class Kind:
    name: str
    scope: str  # one the person's assistant already holds; this tool brings none of its own
    route: str
    params: dict[str, str]
    view: Callable[[dict[str, Any], str], tuple[str, str, str]]  # title, note, page


def _booking(item: dict[str, Any], lang: str) -> tuple[str, str, str]:
    start = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
    calendar = "gregorian" if lang == "en" else "jalali"
    when = when_text(start, "Asia/Tehran", calendar, lang)
    note = " / ".join(filter(None, (item["guest"]["name"], when)))
    return item["event_type"]["title"], note, f"/app/bookings/{item['id']}"


KINDS = (
    # "team" gives the whole company to those who may see it and everybody else their own meetings
    Kind("booking", "vaght.bookings:read", "/bookings", {"scope": "team"}, _booking),
    Kind(
        "event_type",
        "vaght.event_types:read",
        "/event-types",
        {},
        lambda item, _: (item["title"], item["slug"], f"/app/event-types/{item['id']}"),
    ),
)


async def _found(
    http: httpx.AsyncClient, kind: Kind, q: str, limit: int, headers: dict[str, str]
) -> tuple[int, list[dict[str, Any]]]:
    params = {**kind.params, "q": q, "limit": str(limit)}
    response = await http.get(f"/v1{kind.route}", params=params, headers=headers)
    if response.status_code in {
        400,
        401,
        403,
        404,
        422,
    }:  # no right here, or words nothing can match
        return 0, []
    if response.status_code != 200:
        raise ToolError("search-unavailable", "The search did not answer; try again")
    page = response.json()
    lang = "en" if headers["accept-language"].startswith("en") else "fa"
    rows = []
    for item in page["items"]:
        title, note, path = kind.view(item, lang)
        rows.append(
            {"id": item["id"], "kind": kind.name, "title": title, "note": note, "url": path}
        )
    return page["total"], rows


async def search(ctx: Context, deps: ToolDeps, q: str, limit: int) -> dict[str, Any]:
    request = ctx.request_context.request
    auth = request.headers.get("authorization", "") if request is not None else ""
    if request is None or not auth.lower().startswith("bearer "):
        raise ToolError("unauthenticated", "Authentication required")
    token, org = auth[7:], request.headers.get("x-resana-org")
    try:
        principal = principal_from_claims(await gateway.decode_token(token), token, org)
        await count_call(deps, principal)
    except Problem as exc:
        raise ToolError(exc.slug, exc.detail or exc.title) from exc
    outside = principal.is_agent and not principal.assistant
    kinds = [k for k in KINDS if k.scope in principal.scopes and not (outside and k.scope in OURS)]
    if not fold(q) or not kinds:
        return {"total": 0, "items": []}
    headers = {
        "Authorization": f"Bearer {token}",
        "accept-language": request.headers.get("accept-language", "fa"),
    } | ({"x-resana-org": org} if org else {})
    mark = CLEARED.set(principal)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=deps.app, raise_app_exceptions=False),
            base_url="http://localhost",
            timeout=5,
        ) as http:
            found = [await _found(http, kind, q, limit, headers) for kind in kinds]
    finally:
        CLEARED.reset(mark)
    # the newest of each kind in turn, so that many of one kind do not hide the other
    turns = zip_longest(*(rows for _, rows in found))
    items = [row for turn in turns for row in turn if row is not None][:limit]
    base = str(get_settings().web_url).rstrip("/")
    return {
        "total": sum(total for total, _ in found),
        "items": [{**row, "url": base + row["url"]} for row in items],
    }
