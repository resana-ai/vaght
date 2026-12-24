"""Messenger connections against the real Telegram Bot API.

A bot whose token Telegram no longer accepts gets a problem back for the post. The connection is
marked `error` and `core.connection.failed` goes out, so a person can reconnect. Both survive the
failed request's rollback.

The success path needs a real bot token and channel, which this suite does not have, so it is not
exercised here. Bale's API (tapi.bale.ai) is not reachable from every network, so it is not tested
either.

A Core hosted in Iran reaches Telegram through a relay (``CORE_TELEGRAM_API_URL``); one test puts a
relay process between Core and the real Bot API."""

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import uvicorn
from harness import Core, authorize, free_port, new_org, service, sign_up
from sqlalchemy import select
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from resana_core.crypto import seal
from resana_core.kit.ids import new_id
from resana_core.models import Connection, OutboxEvent

pytestmark = pytest.mark.network

V1 = "/platform/v1"


async def test_a_bot_telegram_refuses_marks_the_connection_and_tells_products(
    core: Core,
) -> None:
    owner = await sign_up(core, "Channel Owner")
    org = await new_org(core, owner, "Channel Owner Co")
    fori = await service(core, "fori-api", org)
    # A connection made while its token worked; the token has since been revoked at Telegram.
    connection_id = new_id("conn")
    async with core.rt.sessionmaker() as session, session.begin():
        connection = Connection(
            id=connection_id,
            org_id=org,
            provider="telegram",
            kind="channel",
            display_name="Jobs channel",
            status="active",
            config={"chat_id": "@resana_jobs_test", "title": "Jobs", "username": "resana_jobs"},
            created_by=owner.user_id,
            verified_at=datetime.now(UTC),
        )
        connection.secret_sealed = seal(
            f"{secrets.randbelow(10**9)}:revoked-{secrets.token_hex(8)}",
            purpose="connection",
            context=connection_id,
        )
        session.add(connection)

    posted = await core.http.post(
        f"{V1}/connectors/{connection_id}/messages",
        json={"text": "Barista wanted in Tehran", "url": "https://example.org/jobs/1"},
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert posted.status_code == 422, posted.text
    assert posted.json()["type"].endswith("provider_invalid_token")

    async with core.rt.sessionmaker() as session:
        stored = await session.get(Connection, connection_id)
        events = (
            await session.scalars(select(OutboxEvent).where(OutboxEvent.key == connection_id))
        ).all()
    assert stored is not None
    assert stored.status == "error"
    assert stored.last_error
    failed = [e.payload["data"] for e in events if e.payload["type"] == "core.connection.failed"]
    assert failed == [
        {
            "connection_id": connection_id,
            "org_id": org,
            "provider": "telegram",
            "kind": "channel",
            "reason": "invalid_token",
            "product": "fori",
        }
    ]
    listed = await core.http.get(f"{V1}/connections", headers=fori)
    assert listed.status_code == 200, listed.text


@contextlib.asynccontextmanager
async def relay(upstream: str) -> AsyncIterator[tuple[str, list[str]]]:
    """A Bot API relay on its own port, as a Core hosted in Iran reaches Telegram through: it
    forwards ``/telegram/{path}`` to ``upstream/{path}`` and keeps the paths it relayed."""
    relayed: list[str] = []

    async def forward(request: Request) -> Response:
        path = request.path_params["path"]
        relayed.append(path.split("/")[-1])  # the method, never the token
        async with httpx.AsyncClient(timeout=30) as http:
            answer = await http.post(
                f"{upstream}/{path}",
                content=await request.body(),
                headers={"Content-Type": request.headers.get("content-type", "application/json")},
            )
        return Response(
            answer.content,
            status_code=answer.status_code,
            media_type=answer.headers.get("content-type"),
        )

    port = free_port()
    app = Starlette(routes=[Route("/telegram/{path:path}", forward, methods=["POST"])])
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    task = asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    assert server.started, "the relay did not start"
    try:
        yield f"http://127.0.0.1:{port}/telegram", relayed
    finally:
        server.should_exit = True
        await task


async def test_core_reaches_telegram_through_the_relay_it_is_given(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``CORE_TELEGRAM_API_URL`` names the relay: connecting a channel asks Telegram through it,
    and Telegram's own refusal of the token comes back the same way."""
    owner = await sign_up(core, "Relay Owner")
    org = await new_org(core, owner, "Relay Owner Co")
    token = await authorize(core, owner.browser, "kadr-web", "openid core.connections:write")
    async with relay("https://api.telegram.org") as (url, relayed):
        monkeypatch.setattr(core.rt.settings, "telegram_api_url", url)
        refused = await core.http.post(
            f"{V1}/connections",
            json={
                "provider": "telegram",
                "bot_token": f"{secrets.randbelow(10**9)}:revoked-{secrets.token_hex(8)}",
                "channel": "@resana_jobs_test",
            },
            headers={"Authorization": f"Bearer {token}", "X-Resana-Org": org},
        )
    assert refused.status_code == 422, refused.text
    assert refused.json()["type"].endswith("connection_invalid_token")
    assert relayed == ["getMe"]
