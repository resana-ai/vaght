"""Talking to products' MCP servers with the official MCP client over streamable HTTP.

Every request carries a delegated token for that product (see :mod:`resana_core.mcp.tokens`), so a
connection is opened per request. Tool lists are the same for every caller of a product; they are
kept for ``CORE_MCP_TOOLS_CACHE_SECONDS`` per process.
"""

import time
from dataclasses import dataclass, field
from typing import Any

import httpx2
import structlog
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, Tool

from resana_core.ai import metrics
from resana_core.ai.config import AiLayerSettings

log = structlog.get_logger(__name__)


class ProductUnavailableError(Exception):
    """The product's MCP server could not be reached or refused Core's token."""


@dataclass(frozen=True, slots=True)
class RemoteTool:
    product: str
    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    title: str | None = None

    @property
    def full_name(self) -> str:
        return f"{self.product}.{self.name}"


def _annotations(tool: Tool) -> dict[str, Any]:
    if tool.annotations is None:
        return {}
    hints = tool.annotations
    out: dict[str, Any] = {}
    if hints.read_only_hint is not None:
        out["readOnlyHint"] = hints.read_only_hint
    if hints.destructive_hint is not None:
        out["destructiveHint"] = hints.destructive_hint
    if hints.idempotent_hint is not None:
        out["idempotentHint"] = hints.idempotent_hint
    if hints.open_world_hint is not None:
        out["openWorldHint"] = hints.open_world_hint
    return out


def _remote(product: str, tool: Tool) -> RemoteTool:
    return RemoteTool(
        product=product,
        name=tool.name,
        title=tool.title,
        description=tool.description or "",
        input_schema=dict(tool.input_schema or {"type": "object"}),
        output_schema=dict(tool.output_schema) if tool.output_schema else None,
        annotations=_annotations(tool),
    )


@dataclass(slots=True)
class Federation:
    settings: AiLayerSettings
    _tools: dict[str, tuple[float, list[RemoteTool]]] = field(default_factory=dict)
    _down: dict[str, float] = field(default_factory=dict)

    def _client(self, url: str, token: str) -> Client:
        http = httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx2.Timeout(self.settings.mcp_product_timeout_seconds),
        )
        return Client(
            streamable_http_client(url, http_client=http),
            cache=None,
            read_timeout_seconds=self.settings.mcp_product_timeout_seconds,
        )

    def cached(self, product: str) -> list[RemoteTool] | None:
        hit = self._tools.get(product)
        if hit is None or hit[0] < time.monotonic():
            return None
        return hit[1]

    def down(self, product: str) -> bool:
        """A product that did not answer is not asked again for a little while."""
        until = self._down.get(product)
        return until is not None and until > time.monotonic()

    def forget(self, product: str | None = None) -> None:
        if product is None:
            self._tools.clear()
        else:
            self._tools.pop(product, None)

    async def list_tools(self, product: str, url: str, token: str) -> list[RemoteTool]:
        cached = self.cached(product)
        if cached is not None:
            return cached
        if self.down(product):
            raise ProductUnavailableError(f"{product} did not answer a moment ago")
        tools: list[RemoteTool] = []
        try:
            async with self._client(url, token) as client:
                cursor: str | None = None
                for _ in range(20):
                    page = await client.list_tools(cursor=cursor)
                    tools.extend(_remote(product, tool) for tool in page.tools)
                    cursor = page.next_cursor
                    if not cursor:
                        break
        except Exception as exc:
            log.warning("mcp.product_list_failed", product=product, error=str(exc)[:300])
            self._down[product] = time.monotonic() + self.settings.mcp_product_retry_seconds
            metrics.MCP_PRODUCT_UP.labels(product).set(0)
            raise ProductUnavailableError(f"{product} did not answer: {exc}") from exc
        self._down.pop(product, None)
        metrics.MCP_PRODUCT_UP.labels(product).set(1)
        self._tools[product] = (time.monotonic() + self.settings.mcp_tools_cache_seconds, tools)
        return tools

    async def call_tool(
        self, product: str, url: str, token: str, tool: str, arguments: dict[str, Any]
    ) -> CallToolResult:
        try:
            async with self._client(url, token) as client:
                return await client.call_tool(tool, arguments)
        except Exception as exc:
            log.warning("mcp.product_call_failed", product=product, tool=tool, error=str(exc)[:300])
            raise ProductUnavailableError(f"{product}.{tool} failed: {exc}") from exc
