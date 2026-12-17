"""Text PostgreSQL cannot store is refused at the edge with a 422 problem, before any handler.

PostgreSQL text and JSONB have no U+0000, and UTF-8 has no unpaired surrogates, yet a URL can carry
``%00`` and JSON can spell both as ``\\u`` escapes. Let through, they fail inside a query or an
INSERT as a 500. A JSON body is parsed here only to be checked: the route receives the same bytes.

The same place keeps a request from filling the memory: a body over the limit is a 413 problem.
"""

import contextlib
import json
from typing import Any
from urllib.parse import parse_qsl

from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from vaght_api.errors import problem_response

MAX_ISSUES = 20
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_BODY_BYTES = 64 * 1024 * 1024  # files; a route that takes one has its own, lower limit
MESSAGES = {
    "null_character": "Text cannot contain the null character (U+0000)",
    "unpaired_surrogate": "Text cannot contain an unpaired surrogate (U+D800 to U+DFFF)",
}

type Loc = list[str | int]


def unstorable(text: str) -> str | None:
    """Why PostgreSQL cannot store the text, or ``None`` when it can."""
    if "\x00" in text:
        return "null_character"
    try:
        text.encode("utf-8")  # json.loads joins valid pairs, so any surrogate left is unpaired
    except UnicodeEncodeError:
        return "unpaired_surrogate"
    return None


def _printable(text: str) -> str:
    """The text with its offending characters escaped, safe to send back in ``loc``."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8").replace("\x00", "\\u0000")


def _issue(loc: Loc, kind: str) -> dict[str, Any]:
    return {"loc": loc, "msg": MESSAGES[kind], "type": kind}


def url_issues(scope: Scope) -> list[dict[str, Any]]:
    issues = []
    if "\x00" in scope["path"]:  # the server has already percent-decoded the path
        issues.append(_issue(["path"], "null_character"))
    query = scope.get("query_string", b"").decode("latin-1")
    for name, value in parse_qsl(query, keep_blank_values=True):
        if kind := (unstorable(name) or unstorable(value)):
            issues.append(_issue(["query", _printable(name)], kind))
    return issues[:MAX_ISSUES]


def json_issues(document: Any) -> list[dict[str, Any]]:
    """Keys and strings of a parsed JSON document that cannot be stored, in document order."""
    issues: list[dict[str, Any]] = []
    pending: list[tuple[Loc, Any]] = [(["body"], document)]
    while pending and len(issues) < MAX_ISSUES:  # a stack, not recursion: any depth json allows
        loc, value = pending.pop()
        if isinstance(value, str):
            if kind := unstorable(value):
                issues.append(_issue(loc, kind))
        elif isinstance(value, dict):
            children: list[tuple[Loc, Any]] = []
            for key, item in value.items():
                if kind := unstorable(key):
                    issues.append(_issue([*loc, _printable(key)], kind))
                children.append(([*loc, _printable(key)], item))
            pending.extend(reversed(children))
        elif isinstance(value, list):
            pending.extend(reversed([([*loc, i], item) for i, item in enumerate(value)]))
    return issues[:MAX_ISSUES]


def is_json(scope: Scope) -> bool:
    """A body FastAPI itself parses as JSON: ``application/json`` or ``application/*+json``."""
    for name, value in scope["headers"]:
        if name == b"content-type":
            media_type = value.decode("latin-1").split(";", 1)[0].strip().lower()
            main, _, sub = media_type.partition("/")
            return bool(main == "application" and (sub == "json" or sub.endswith("+json")))
    return False


def announced(scope: Scope) -> int:
    for name, value in scope["headers"]:
        if name == b"content-length":
            return int(value) if value.isdigit() else 0
    return 0


async def _too_large(scope: Scope, receive: Receive, send: Send) -> None:
    detail = "The request is larger than this service accepts"
    response = problem_response(Request(scope), 413, "too-large", detail, None)
    await response(scope, receive, send)


class TextGuard:
    """Pure ASGI middleware (``app.add_middleware(TextGuard)``)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        json_body = is_json(scope)
        limit = MAX_JSON_BYTES if json_body else MAX_BODY_BYTES
        if announced(scope) > limit:
            await _too_large(scope, receive, send)
            return
        issues = url_issues(scope)
        if not issues and json_body:
            messages: list[Message] = []
            size = 0
            while True:
                message = await receive()
                messages.append(message)
                size += len(message.get("body", b""))
                if size > limit:  # sent in pieces, without a length
                    await _too_large(scope, receive, send)
                    return
                if message["type"] != "http.request" or not message.get("more_body", False):
                    break
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.request")
            with contextlib.suppress(ValueError, RecursionError):  # not JSON: the route answers
                issues = json_issues(json.loads(body))
            receive = _replay(messages, receive)
        elif not json_body:
            receive = _counted(receive, limit)
        if issues:
            response = problem_response(
                Request(scope), 422, "validation-error", "Invalid input", None, errors=issues
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _counted(receive: Receive, limit: int) -> Receive:
    """A body in pieces, without a length, ends like a dropped connection once it passes the limit."""
    size = 0

    async def counted() -> Message:
        nonlocal size
        message = await receive()
        size += len(message.get("body", b""))
        return message if size <= limit else {"type": "http.disconnect"}

    return counted


def _replay(messages: list[Message], receive: Receive) -> Receive:
    pending = list(messages)

    async def replay() -> Message:
        return pending.pop(0) if pending else await receive()

    return replay
