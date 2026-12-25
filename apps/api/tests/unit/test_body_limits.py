"""A request cannot fill the memory of the API, with or without a Content-Length."""

import json
from typing import Any

import anyio

from vaght_api import textguard


def call(headers: list[tuple[bytes, bytes]], pieces: list[bytes]) -> tuple[int | None, int]:
    """The status the guard itself sent (or ``None``) and how many bytes the route received."""
    sent: list[dict[str, Any]] = []
    received = 0
    pending = list(pieces)

    async def route(scope: Any, receive: Any, send: Any) -> None:
        nonlocal received
        while (message := await receive())["type"] == "http.request":
            received += len(message["body"])
            if not message["more_body"]:
                break

    async def receive() -> dict[str, Any]:
        body = pending.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(pending)}

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/x",
        "query_string": b"",
        "headers": headers,
        "server": ("test", 80),
        "scheme": "http",
        "state": {},
    }
    anyio.run(textguard.TextGuard(route), scope, receive, send)
    return (sent[0]["status"] if sent else None), received


JSON = (b"content-type", b"application/json")
MIB = 1024 * 1024


def test_a_large_body_is_refused_before_it_is_read() -> None:
    too_long = str(textguard.MAX_JSON_BYTES + 1).encode()
    assert call([JSON, (b"content-length", too_long)], [b"{}"]) == (413, 0)
    too_long = str(textguard.MAX_BODY_BYTES + 1).encode()
    assert call([(b"content-length", too_long)], [b""]) == (413, 0)


def test_a_body_in_pieces_is_counted() -> None:
    assert call([JSON], [b" " * MIB] * 5) == (413, 0)
    status, received = call([], [b"x" * MIB] * 70)
    assert status is None and received == textguard.MAX_BODY_BYTES


def test_a_normal_body_arrives_whole() -> None:
    body = json.dumps({"text": "سلام"}).encode()
    assert call([JSON], [body[:5], body[5:]]) == (None, len(body))
    assert call([], [b"x" * MIB] * 3) == (None, 3 * MIB)
