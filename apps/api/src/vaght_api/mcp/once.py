"""A tool call that is asked twice acts once, and a slow one answers in time.

Core ends a call after 30 seconds and does not know then what became of it. When the assistant asks
again, Core sends the same ``Idempotency-Key``: the first result is the answer. A call that is still
running after ``WAIT`` answers ``working`` and goes on; asking again with the same words gives its
result, and nothing is done, counted or paid a second time.
"""

import asyncio
import hashlib
import json
import time
from typing import Any

import structlog
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as SdkToolError
from mcp.types import CallToolResult, TextContent

from vaght_api import mcp as gateway
from vaght_api.idempotency import IdempotencyStore

log = structlog.get_logger()
WAIT = 24.0  # seconds; Core gives up at 30
KEEP = 3600  # a result is kept an hour for the same key
FRESH = 900  # the answer of a model is used again for the same words for a quarter of an hour
LOST = 600  # a call without an end after ten minutes was cut off by a restart
# tools that wait for a language model: none here yet
SLOW: frozenset[str] = frozenset()


def _say(status: str, message: str) -> CallToolResult:
    said = {"status": status, "message": message}
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(said))], structured_content=said
    )


WORKING = (
    "This takes a little longer and goes on by itself. Call the same tool again in about 20 seconds "
    "with exactly the same arguments: you get the result, and nothing is done or counted twice."
)


class OnceServer(MCPServer[Any]):
    """The product's MCP server; ``deps`` and ``changing`` are set by ``build_mcp``."""

    deps: Any = None
    changing: frozenset[str] = frozenset()
    _running: set[asyncio.Task[Any]]

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        slow = name in SLOW
        who = await self._who(name, context) if slow or name in self.changing else None
        store: IdempotencyStore | None = getattr(
            getattr(self.deps.app, "state", None), "idempotency", None
        )
        if who is None or store is None:
            return await super().call_tool(name, arguments, context)
        words = _digest(name, json.dumps(arguments, sort_keys=True, ensure_ascii=False))
        given = context.request_context.request.headers.get("idempotency-key")
        same_key = f"tool:{_digest(who, given)}" if given else None
        same_words = f"tool:{_digest(who, words)}"
        for place in filter(None, (same_key, same_words)):
            mark = f"{words}|{int(time.time())}"
            found = await store.reserve(place, mark)
            if found is None:
                continue
            what, _, at = str(found["fingerprint"]).partition("|")
            age = time.time() - int(at or 0)
            if place == same_words and same_key:
                # the new key belongs to the call that is found here, and to its answer
                if "answer" in found and age < FRESH:
                    await store.complete(same_key, found, ttl=KEEP)
                else:
                    await store.release(same_key)
            if what != words:
                raise SdkToolError("idempotency-key-reused: this key was used for another call")
            if "answer" in found or "error" in found:
                if place == same_key or age < FRESH:
                    if place == same_words and not slow:
                        await store.release(place)  # told once: the next same call is a new one
                    return _replay(found)
            elif age < LOST:
                return _say("working", WORKING)
            else:
                await store.release(place)
                raise SdkToolError(
                    "result-unknown: this call was cut off and may have been done. "
                    "Look at the item first, then try again."
                )
            await store.release(place)
            await store.reserve(place, mark)

        async def act() -> Any:
            return await MCPServer.call_tool(self, name, arguments, context)

        task = asyncio.create_task(act())
        places = [p for p in (same_key, same_words) if p]
        try:
            done, _ = await asyncio.wait({task}, timeout=WAIT)
        except (
            asyncio.CancelledError
        ):  # the caller hung up; the work goes on and its result is kept
            self._later(store, task, places, words)
            raise
        if done:
            await self._keep(store, task, places, words, drop=None if slow else same_words)
            return task.result()
        log.info("tool_works_on", tool=name)
        self._later(store, task, places, words)
        return _say("working", WORKING)

    def _later(
        self, store: IdempotencyStore, task: asyncio.Task[Any], places: list[str], words: str
    ) -> None:
        async def finish() -> None:
            await asyncio.wait({task})
            await self._keep(store, task, places, words, drop=None, late=True)

        rest = asyncio.create_task(finish())
        self._running = getattr(self, "_running", set()) | {rest}
        rest.add_done_callback(self._running.discard)

    async def _who(self, name: str, context: Any) -> str | None:
        """Whose results these are. Without a valid token or the tool's scope the tool itself refuses."""
        request = getattr(getattr(context, "request_context", None), "request", None)
        if request is None:
            return None
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return None
        try:
            claims = await gateway.decode_token(auth[7:])
        except Exception:  # the tool answers it with its own words
            return None
        org = request.headers.get("x-resana-org") or claims.get("org_id") or ""
        return "\0".join(
            [
                str(claims.get("sub")),
                org,
                json.dumps([claims.get("azp"), claims.get("act") and "agent"]),
                str(claims.get("scope")),
            ]
        )

    async def _keep(
        self,
        store: IdempotencyStore,
        task: asyncio.Task[Any],
        places: list[str],
        words: str,
        *,
        drop: str | None,
        late: bool = False,
    ) -> None:
        error = task.exception() if not task.cancelled() else SdkToolError("The call was cut off")
        record: dict[str, Any] = {"fingerprint": f"{words}|{int(time.time())}", "status": "done"}
        if error is not None:
            text = (
                str(error)
                if isinstance(error, SdkToolError)
                else "internal-error: The product did not answer"
            )
            record["error"] = text
        else:
            result = task.result()
            record["answer"] = result.model_dump(mode="json", by_alias=True)
            state = (result.structured_content or {}).get("status")
            if state in {
                "pending_approval",
                "requires_human",
            }:  # after the yes the same call must act
                drop = "all"
        for place in places:
            if drop in {place, "all"} or (error is not None and not late):
                await store.release(place)
            else:
                await store.complete(place, record, ttl=KEEP)


def _replay(found: dict[str, Any]) -> CallToolResult:
    if "error" in found:
        raise SdkToolError(str(found["error"]))
    return CallToolResult.model_validate(found["answer"])


def _digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()
