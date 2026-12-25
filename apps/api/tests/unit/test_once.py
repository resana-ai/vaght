"""One call of a tool is done once, also when Core gave up waiting and asks again."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from vaght_api import mcp as gateway
from vaght_api.idempotency import MemoryStore
from vaght_api.mcp import once

pytestmark = pytest.mark.anyio
SLOW = "ask_the_model"


class Tools:
    def __init__(self, http: AsyncClient) -> None:
        self.http = http
        self.done: list[str] = []
        self.release = asyncio.Event()

    async def call(
        self,
        name: str,
        text: str = "a",
        *,
        key: str | None = None,
        who: str = "usr_a",
        org: str = "org_a",
    ) -> dict[str, Any]:
        headers = {
            "x-resana-org": org,
            "authorization": f"Bearer {who}",
            "accept": "application/json, text/event-stream",
        }
        if key:
            headers["idempotency-key"] = key
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": {"text": text}},
        }
        return (await self.http.post("/", json=body, headers=headers)).json()["result"]  # type: ignore[no-any-return]


@pytest.fixture
async def tools(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Tools]:
    async def decode(token: str) -> dict[str, Any]:
        return {"sub": token, "org_id": "org_a", "azp": "resana-core", "scope": "x"}

    monkeypatch.setattr(gateway, "decode_token", decode)
    monkeypatch.setattr(once, "SLOW", frozenset({SLOW}))
    monkeypatch.setattr(once, "WAIT", 0.05)
    server = once.OnceServer("test")
    server.deps = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(idempotency=MemoryStore()))
    )
    server.changing = frozenset({"change", "ask_a_person"})
    app = server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["test"]),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        told = Tools(http)

        @server.tool()
        async def change(text: str) -> dict[str, Any]:
            told.done.append(text)
            if text == "wrong":
                raise ToolError("validation-error: no")
            if text == "slow":
                await told.release.wait()
            return {"status": "ok", "number": len(told.done)}

        @server.tool()
        async def ask_the_model(text: str) -> dict[str, Any]:
            told.done.append(text)
            await told.release.wait()
            if text == "breaks":
                raise ToolError("ai-unavailable: try later")
            return {"status": "ok", "number": len(told.done)}

        @server.tool()
        async def ask_a_person(text: str) -> dict[str, Any]:
            told.done.append(text)
            return {"status": "pending_approval"} if len(told.done) == 1 else {"status": "ok"}

        @server.tool()
        async def read(text: str) -> dict[str, Any]:
            told.done.append(text)
            return {"status": "ok"}

        async with server.session_manager.run():
            yield told


def said(result: dict[str, Any]) -> str:
    return str(result["structuredContent"]["status"])


async def test_the_same_key_gives_the_first_result(tools: Tools) -> None:
    first = await tools.call("change", key="k1")
    assert said(first) == "ok" and await tools.call("change", key="k1") == first
    assert tools.done == ["a"]
    other = await tools.call("change", "b", key="k1")
    assert other["isError"] and "idempotency-key-reused" in str(other) and tools.done == ["a"]
    await tools.call("change", key="k1", who="usr_b")  # somebody else's key is another key
    await tools.call("change", key="k2")  # the person wants the same change once more
    await tools.call("change")
    assert tools.done == ["a"] * 4


async def test_a_refused_call_can_be_tried_again(tools: Tools) -> None:
    for _ in range(2):
        assert (await tools.call("change", "wrong", key="k1"))["isError"]
    assert tools.done == ["wrong", "wrong"]


async def test_a_slow_answer_is_fetched_with_the_same_words(tools: Tools) -> None:
    assert said(await tools.call(SLOW, key="k1")) == "working"
    assert said(await tools.call(SLOW, key="k2")) == "working"
    assert said(await tools.call(SLOW)) == "working"
    tools.release.set()
    await asyncio.sleep(0.05)
    found = await tools.call(SLOW, key="k3")
    assert said(found) == "ok" and await tools.call(SLOW, key="k3") == found
    assert await tools.call(SLOW, key="k1") == found and tools.done == ["a"]
    await tools.call(SLOW, who="usr_b")  # another person never gets it
    await tools.call(SLOW, "b")
    assert tools.done == ["a", "a", "b"]


async def test_a_slow_change_is_done_once_and_told_once(tools: Tools) -> None:
    assert said(await tools.call("change", "slow", key="k1")) == "working"
    tools.release.set()
    await asyncio.sleep(0.05)
    found = await tools.call("change", "slow", key="k2")
    assert said(found) == "ok" and await tools.call("change", "slow", key="k2") == found
    assert tools.done == ["slow"]
    await tools.call("change", "slow", key="k3")  # after the answer the same words are a new wish
    assert tools.done == ["slow", "slow"]


async def test_a_late_error_is_told(tools: Tools) -> None:
    assert said(await tools.call(SLOW, "breaks")) == "working"
    tools.release.set()
    await asyncio.sleep(0.05)
    assert "ai-unavailable" in str(await tools.call(SLOW, "breaks")) and tools.done == ["breaks"]


async def test_after_the_yes_the_same_call_acts(tools: Tools) -> None:
    assert said(await tools.call("ask_a_person", key="k1")) == "pending_approval"
    assert said(await tools.call("ask_a_person", key="k1")) == "ok"


async def test_a_call_cut_off_by_a_restart_is_not_repeated_blindly(
    tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert said(await tools.call("change", "slow", key="k1")) == "working"
    monkeypatch.setattr(once, "LOST", 0)
    assert "result-unknown" in str(await tools.call("change", "slow", key="k1")) and tools.done == [
        "slow"
    ]
    tools.release.set()


async def test_reading_is_never_kept(tools: Tools) -> None:
    await tools.call("read", key="k1")
    await tools.call("read", key="k1")
    assert tools.done == ["a", "a"]


async def test_every_tool_that_waits_for_a_model_exists(
    tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vaght_api.mcp.tools import CATALOG

    monkeypatch.undo()
    assert set(CATALOG) >= once.SLOW and once.WAIT < 30


async def test_another_person_or_company_never_gets_the_answer(tools: Tools) -> None:
    for name, words, key in ((SLOW, "mine", None), ("change", "slow", "k1")):
        tools.done.clear()
        tools.release.clear()
        assert said(await tools.call(name, words, key=key)) == "working"
        tools.release.set()
        await asyncio.sleep(0.05)
        # the same words and the same key, asked by somebody else: their own call, their own answer
        other = await tools.call(name, words, key=key, who="usr_b")
        elsewhere = await tools.call(name, words, key=key, org="org_b")
        assert other["structuredContent"]["number"] == 2
        assert elsewhere["structuredContent"]["number"] == 3
        mine = await tools.call(name, words, key=key)
        assert mine["structuredContent"]["number"] >= 1
        assert len(tools.done) == 3
