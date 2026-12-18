"""One line of ``actions.py`` gives one MCP tool that calls the page's own REST route.

The call runs in this process with the caller's own token, so scope, role, validation, limits and
records are the same code as in the pages. ``read`` and ``write`` act; ``outward`` passes ``gate``
first and waits for the person's yes; ``critical`` never acts: it answers with the page where the
person presses the button and with what to fill in there.
"""

import inspect
import keyword
import re
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from functools import cache
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx
from fastapi.routing import iter_route_contexts
from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field
from pydantic_core import PydanticUndefined, to_jsonable_python

from vaght_api import mcp as gateway
from vaght_api.errors import Problem
from vaght_api.mcp import (
    Authority,
    ToolDeps,
    ToolError,
    arguments_of,
    count_call,
    gate,
)
from vaght_api.security import CLEARED, Principal, principal_from_claims

ROWS = 20
REQUIRED = inspect.Parameter.empty


@dataclass(frozen=True)
class Action:
    name: str
    authority: Authority
    scope: str
    route: str  # "PATCH /event-types/{event_type_id}", without the version
    page: str  # where a person sees or does this
    text: str  # the first sentence says the action in the words people use: Core finds a tool by it
    undo: str | None = None
    row: str | None = None  # the page of one row of a list
    without: tuple[str, ...] = ()  # fields that only the page may change
    only: tuple[str, ...] | None = None  # the fields of a tool that does one of several changes
    # fields the caller must send, though the route has a default: it replaces them, or they decide
    # who, when or how much, and nobody would see that the default did
    must: tuple[str, ...] = ()
    current: str | None = None  # the list that holds the item's version, when it has no own GET
    fixed: tuple[tuple[str, Any], ...] = ()  # fields this tool always sends


@dataclass(frozen=True)
class Input:
    name: str  # what the tool calls it
    source: str  # what the route calls it
    place: Literal["path", "query", "body", "tool"]  # "tool": the route never sees it
    annotation: Any
    default: Any


@cache
def routes() -> dict[str, Any]:
    from vaght_api.api.v1 import router

    return {
        f"{method} {route.path}": route
        for route in iter_route_contexts(router.routes)
        if getattr(route, "dependant", None) is not None
        for method in route.methods or ()
    }


def _dependants(dependant: Any) -> Iterator[Any]:
    yield dependant
    for sub in dependant.dependencies:
        yield from _dependants(sub)


def _name(source: str) -> str:
    return f"{source}_" if keyword.iskeyword(source) else source


def _input(source: str, field: Any, place: Literal["path", "query", "body"]) -> Input:
    marks = [
        *field.metadata,
        *([Field(description=field.description)] if field.description else []),
    ]
    annotation = Annotated[field.annotation, *marks] if marks else field.annotation
    default = REQUIRED if field.is_required() else field.get_default(call_default_factory=True)
    if default is PydanticUndefined:
        default = None
    if place == "query" and source == "limit":
        default = ROWS
    return Input(_name(source), source, place, annotation, default)


def inputs(action: Action) -> list[Input]:
    """The tool's arguments, read from the route: its path, its query and the fields of its body."""
    route = routes()[action.route]
    found: dict[str, Input] = {}
    for dependant in _dependants(route.dependant):
        for param in dependant.path_params:
            found.setdefault(param.alias, _input(param.alias, param.field_info, "path"))
        for param in dependant.query_params:
            found.setdefault(param.alias, _input(param.alias, param.field_info, "query"))
    model = _body(route)
    if model is not None:
        for name, field in model.model_fields.items():
            source = field.alias or name
            if source in action.without or source in dict(action.fixed):
                continue
            if action.only is not None and source not in action.only:
                continue
            one = _input(source, field, "body")
            found[source] = replace(one, default=REQUIRED) if source in action.must else one
    if (
        action.authority is Authority.READ
        and action.name.startswith(("list_", "search_"))
        and not {"limit", "page"} & found.keys()
    ):
        about = f"{ROWS} rows a page; the answer says how many there are"
        number = Annotated[int, Field(ge=1, description=about)]
        found["page"] = Input("page", "page", "tool", number, 1)
    return sorted(found.values(), key=lambda one: one.default is not REQUIRED)


def _body(route: Any) -> type[BaseModel] | None:
    field = route.body_field
    model = field.field_info.annotation if field is not None else None
    return model if inspect.isclass(model) and issubclass(model, BaseModel) else None


def _versioned(route: Any) -> bool:
    return any(
        param.alias.lower() == "if-match"
        for dependant in _dependants(route.dependant)
        for param in dependant.header_params
    )


async def _caller(ctx: Context, action: Action, link: str, ours: frozenset[str]) -> Principal:
    """The person and the agent of this call. The route itself checks the organisation and role."""
    request = ctx.request_context.request
    auth = request.headers.get("authorization", "") if request is not None else ""
    if request is None or not auth.lower().startswith("bearer "):
        raise ToolError("unauthenticated", "Authentication required")
    token = auth[7:]
    claims = await gateway.decode_token(token)
    principal = principal_from_claims(claims, token, request.headers.get("x-resana-org"))
    if action.scope not in principal.scopes:
        raise ToolError(
            "insufficient-scope",
            f"Missing scope {action.scope}: the assistant may not do this yet. The person can do it "
            f"on the page: {link}",
        )
    if principal.is_agent and not principal.assistant and {action.scope, action.name} & ours:
        raise ToolError(
            "human-only", f"Only the person or Resana's own assistant can do this. The page: {link}"
        )
    return principal


def _shown(value: Any, hidden: frozenset[str]) -> Any:
    if isinstance(value, dict):
        return {k: _shown(v, hidden) for k, v in value.items() if k not in hidden}
    if isinstance(value, list):
        return [_shown(item, hidden) for item in value]
    return value


def _refusal(response: httpx.Response, link: str) -> ToolError:
    try:
        problem = response.json()
    except ValueError:
        problem = {}
    slug = str(problem.get("type") or "").rsplit("/", 1)[-1] or f"http-{response.status_code}"
    why = problem.get("detail") or problem.get("title") or "The product did not answer"
    more = "; ".join(
        f"{'.'.join(str(x) for x in e.get('loc') or [e.get('field') or e.get('name') or ''])}: "
        f"{e.get('msg') or e.get('message') or e.get('reason') or ''}"
        for e in problem.get("errors") or problem.get("invalid_params") or []
        if isinstance(e, dict)
    )
    step = "Try again in a moment" if response.status_code >= 500 else "Correct it, or do it here"
    return ToolError(
        slug, f"{why}{f' ({more})' if more else ''}. Nothing was changed. {step}: {link}"
    )


def _clip(
    result: Any, action: Action, base: str, page: int = 1, limit: int = ROWS
) -> tuple[Any, str | None]:
    """The rows, each with the address of its own page, and what the answer leaves out.

    A route with its own ``limit`` is never cut here: its cursor would skip what was cut.
    """
    rows = result.get("items") if isinstance(result, dict) else result
    if not isinstance(rows, list):
        return result, None
    names = {one.name for one in inputs(action)}
    left = None
    if "page" in names:
        first, total = (page - 1) * ROWS, len(rows)
        rows = rows[first : first + ROWS]
        if total > ROWS or page > 1:
            left = f"{first + 1 if rows else 0}-{first + len(rows)} of {total} shown"
            if first + ROWS < total:
                left += f"; call again with page={page + 1} for the next ones"
    elif "limit" in names and isinstance(result, dict) and result.get("next_cursor"):
        left = f"{len(rows)} shown and there are more; call again with cursor=next_cursor"
    elif "limit" in names and "cursor" not in names and len(rows) >= limit:
        left = f"{len(rows)} shown, as many as asked for: there may be more; raise limit or narrow the search"
    if action.row:
        for item in rows:
            if isinstance(item, dict):
                item["page"] = base + _fill(action.row, item)
    return ({**result, "items": rows} if isinstance(result, dict) else rows), left


def _fill(page: str, values: dict[str, Any]) -> str:
    def component(match: re.Match[str]) -> str:
        return quote(str(values.get(match[1]) or ""), safe="")

    return re.sub(r"\{(\w+)\}", component, page).rstrip("/")


# "." and ".." are steps in an address, every other character here is only itself
_PART = re.compile(r"(?!\.{1,2}\Z)[A-Za-z0-9_.:-]+")


def _parts(action: Action, values: dict[str, Any]) -> dict[str, str]:
    """The values of an address, checked. A value with "/", "?", "%" or ".." would lead the call to
    another route, after the approval of this one."""
    # A handoff page can use a body field even when the API route is static.
    page_fields = set(re.findall(r"\{(\w+)\}", action.page))
    parts: dict[str, str] = {}
    for field in inputs(action):
        if field.name not in values or (field.place != "path" and field.name not in page_fields):
            continue
        text = str(values[field.name])
        if not _PART.fullmatch(text):
            raise ToolError(
                "validation-error",
                f"{field.name}: use the id or name exactly as a tool or page gave it. Nothing was done",
            )
        if field.place == "path":
            parts[field.source] = quote(text, safe="")
    return parts


async def run(
    deps: ToolDeps,
    action: Action,
    ctx: Context,
    given: dict[str, Any],
    hidden: frozenset[str],
    person: frozenset[str],
    ours: frozenset[str],
) -> dict[str, Any]:
    fields = inputs(action)
    # an argument left at its default means "not said": the route keeps what is not sent
    values = {
        f.name: to_jsonable_python(given[f.name])
        for f in fields
        if f.name in given and (f.default is REQUIRED or given[f.name] != f.default)
    }
    address = _parts(action, values)  # before the person is asked anything
    base = str(deps.settings.web_url).rstrip("/")
    link = base + _fill(action.page, values)
    principal = await _caller(ctx, action, link, ours)
    await count_call(deps, principal)
    first = action.text.split(". ")[0].rstrip(".")
    if action.authority is Authority.CRITICAL or (principal.agent and action.name in person):
        return {
            "status": "requires_human",
            "message": f"Nothing was done. {first}: give the person this link, they press the button there.",
            "link": link,
            "to_fill_in": values,
        }
    parts: dict[str, dict[str, Any]] = {"path": {}, "query": {}, "body": dict(action.fixed)}
    for field in fields:
        if field.place == "tool":
            continue
        if field.name in values:
            parts[field.place][field.source] = values[field.name]
        elif field.source == "limit" and field.place == "query":
            parts["query"]["limit"] = field.default
    method, path = action.route.split(" ", 1)
    if method == "PATCH" and not parts["body"]:
        raise ToolError("validation-error", "Say at least one thing to change")
    if action.authority is Authority.OUTWARD:
        waiting = await gate(
            deps,
            principal,
            authority=action.authority,
            action=action.name,
            arguments=arguments_of(ctx),
            summary=f"{first}: {link}",
        )
        if waiting is not None:
            return {
                **waiting,
                "message": "Nothing was done yet: the person must agree in Resana first.",
                "link": link,
            }
    headers = {"Authorization": f"Bearer {principal.token}"}
    request = ctx.request_context.request
    for name in ("x-resana-org", "accept-language"):
        if request is not None and (value := request.headers.get(name)):
            headers[name] = value
    url = "/v1" + path.format(**address)
    before: dict[str, Any] = {}
    mark = CLEARED.set(principal)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=deps.app, raise_app_exceptions=False),
            base_url="http://localhost",
            timeout=60,
        ) as http:
            if _versioned(routes()[action.route]):
                before = await _current(http, action, url, parts["path"], headers, link)
                headers["If-Match"] = f'"{before.pop("__version")}"'
            response = await http.request(
                method,
                url,
                params=parts["query"],
                json=parts["body"] if routes()[action.route].body_field is not None else None,
                headers=headers,
            )
    finally:
        CLEARED.reset(mark)
    if response.status_code >= 400:
        raise _refusal(response, link)
    is_json = "json" in response.headers.get("content-type", "")
    result = _shown(response.json(), hidden) if response.content and is_json else None
    if action.name == "update_booking_page" and isinstance(result, dict):
        # Echo the change and its version without copying the owner's profile into a receipt.
        visible = {"id", "status", "version", *parts["body"]}
        result = {key: value for key, value in result.items() if key in visible}
    result, left = _clip(
        result, action, base, int(values.get("page", 1)), int(values.get("limit", ROWS))
    )
    known = {**(result if isinstance(result, dict) else {}), **values}
    answer: dict[str, Any] = {"status": "ok", "link": base + _fill(action.page, known)}
    if action.authority is not Authority.READ:
        answer["changed"] = first
        answer["undo"] = action.undo or "This cannot be undone by the assistant."
        if old := {k: v for k, v in before.items() if k in parts["body"] and k not in hidden}:
            answer["before"] = old
    if left:
        answer["shown"] = left
    answer["result"] = result
    return answer


async def _current(
    http: httpx.AsyncClient,
    action: Action,
    url: str,
    path: dict[str, Any],
    headers: dict[str, str],
    link: str,
) -> dict[str, Any]:
    """The item as it is now: its version for ``If-Match`` and the values a change replaces."""
    found = await http.get(f"/v1{action.current}" if action.current else url, headers=headers)
    if found.status_code >= 400:
        raise _refusal(found, link)
    item = found.json()
    if action.current:
        rows = item["items"] if isinstance(item, dict) else item
        item = next((row for row in rows if row.get("id") in path.values()), None)
        if item is None:
            raise ToolError("not-found", f"There is no such item. Nothing was changed: {link}")
    version = (found.headers.get("etag") or "").strip('"') or item.get("version")
    return {**item, "__version": version}


def _tool(
    deps: ToolDeps,
    action: Action,
    hidden: frozenset[str],
    person: frozenset[str],
    ours: frozenset[str],
) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def call(ctx: Context, **given: Any) -> dict[str, Any]:
        try:
            return await run(deps, action, ctx, given, hidden, person, ours)
        except Problem as exc:
            raise ToolError(exc.slug, exc.detail or exc.title) from exc

    fields = inputs(action)
    call.__name__ = action.name
    call.__annotations__ = {
        "ctx": Context,
        **{f.name: f.annotation for f in fields},
        "return": dict[str, Any],
    }
    call.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [
            inspect.Parameter("ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=Context),
            *(
                inspect.Parameter(
                    f.name,
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=f.annotation,
                    default=f.default,
                )
                for f in fields
            ),
        ],
        return_annotation=dict[str, Any],
    )
    return call


def add_actions(
    server: MCPServer[Any],
    deps: ToolDeps,
    actions: tuple[Action, ...],
    hidden: frozenset[str],
    person: frozenset[str],
    ours: frozenset[str],
) -> None:
    for action in actions:
        server.add_tool(
            _tool(deps, action, hidden, person, ours), name=action.name, description=action.text
        )


def _mark(action: Action, person: frozenset[str], ours: frozenset[str]) -> str:
    if action.name in person:
        return " (person)"
    return " (own)" if {action.scope, action.name} & ours else ""


def table(
    product: str,
    actions: tuple[Action, ...],
    covered: dict[str, str],
    no_tool: dict[str, str],
    classes: dict[str, str],
    person: frozenset[str],
    ours: frozenset[str],
) -> str:
    """docs/agent-actions.md."""
    lines = [
        f"# What the assistant can do in {product}",
        "",
        f"Printed by `python -m {__name__.rsplit('.', 1)[0]}.actions`; do not edit it here. A test compares",
        "it with the routes of the API: a new action without a tool or a reason fails.",
        "",
        "- `read` looks. `write` changes only the person's own account or company and can be undone.",
        "- `outward`: another person sees it, or it books or sends. It waits until the person agrees.",
        "- `critical`: the tool does nothing. It answers with the page and what to fill in there.",
        "- `(person)`: the route answers only a person. An agent gets the page, as for `critical`.",
        "- `(own)`: only Resana's own assistant may do it; an outside app cannot.",
        "",
        "| Action of the API | Tool | Class | Page |",
        "|---|---|---|---|",
    ]
    by_route: dict[str, list[Action]] = {}
    for action in actions:
        by_route.setdefault(action.route, []).append(action)
    for route in routes():
        if route in by_route:
            lines.extend(
                f"| `{route}` | `{action.name}` | {action.authority.value}{_mark(action, person, ours)} | `{action.page}` |"
                for action in by_route[route]
            )
        elif route in covered:
            lines.append(f"| `{route}` | `{covered[route]}` | {classes[covered[route]]} | |")
        else:
            lines.append(f"| `{route}` | none: {no_tool.get(route, 'MISSING')} | | |")
    return "\n".join(lines) + "\n"
