"""The model catalog: what each model can do, what it costs and whether it is free.

Synced from OpenRouter (``GET /api/v1/models`` and ``/api/v1/embeddings/models``) every few hours by
the scheduler, persisted in ``platform.ai_models`` so every replica routes on the same snapshot, and
seeded from ``data/openrouter_models.json`` for offline development and first boot.
"""

import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import httpx
import structlog
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from resana_core.models import AiModel

log = structlog.get_logger(__name__)

SEED = Path(__file__).resolve().parent / "data" / "openrouter_models.json"
_SIZE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)b(?![a-z])", re.IGNORECASE)
_ACTIVE_SIZE = re.compile(r"-a(\d+(?:\.\d+)?)b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    name: str = ""
    kind: str = "chat"
    provider: str = "openrouter"
    context_length: int = 8192
    max_output: int | None = None
    input_modalities: frozenset[str] = frozenset({"text"})
    output_modalities: frozenset[str] = frozenset({"text"})
    prompt_price: float = 0.0
    completion_price: float = 0.0
    parameters: frozenset[str] = frozenset()
    expires: date | None = None
    region: str = "global"
    external: bool = True
    base_url: str | None = None
    api_key_env: str | None = None

    @property
    def free(self) -> bool:
        return self.id.endswith(":free")

    @property
    def tools(self) -> bool:
        return "tools" in self.parameters

    @property
    def json_schema(self) -> bool:
        return "structured_outputs" in self.parameters

    @property
    def json_object(self) -> bool:
        return "response_format" in self.parameters or "structured_outputs" in self.parameters

    @property
    def reasoning(self) -> bool:
        return "reasoning" in self.parameters or "include_reasoning" in self.parameters

    @property
    def vision(self) -> bool:
        return "image" in self.input_modalities

    @property
    def audio(self) -> bool:
        return "audio" in self.input_modalities

    def expired(self, today: date | None = None) -> bool:
        return self.expires is not None and self.expires <= (today or datetime.now(UTC).date())

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return input_tokens * self.prompt_price + output_tokens * self.completion_price

    def prior(
        self,
        overrides: dict[str, float] | None = None,
        *,
        size_weight: float = 0.12,
        capability_bonus: float = 0.04,
    ) -> float:
        """Quality prior in [0.2, 0.95] before any call was observed, derived from catalog data.

        Parameter count (from the id), context window and capability breadth (tools, structured
        outputs, reasoning) raise it; ``CORE_AI_MODEL_PRIORS`` overrides it per model pattern.
        Observed success and latency (EWMA in Valkey) dominate the score once calls flow.
        """
        for pattern, value in (overrides or {}).items():
            if fnmatchcase(self.id, pattern):
                return max(0.01, min(1.0, float(value)))
        size = _parameters_billion(self.id)
        base = 0.35 + size_weight * math.log10(max(size, 0.5) * 2) if size else 0.5
        breadth = sum((self.tools, self.json_schema, self.reasoning))
        context = min(1.0, math.log2(max(self.context_length, 4096) / 4096) / 8)
        value = base + capability_bonus * breadth + capability_bonus * context
        return round(max(0.2, min(0.95, value)), 3)


def _parameters_billion(model_id: str) -> float | None:
    sizes = [float(m) for m in _SIZE.findall(model_id.split("/", 1)[-1])]
    return max(sizes) if sizes else None


def _price(value: Any) -> float:
    try:
        number = float(value)
    except TypeError, ValueError:
        return 0.0
    return number if number > 0 and math.isfinite(number) else 0.0


def _date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _names(values: Any) -> frozenset[str]:
    """Modalities and parameters as names. The chat listing gives strings; the embeddings
    listing gives objects such as ``{"type": "text", "supported_inputs": {...}}``."""
    out: set[str] = set()
    for value in values or ():
        if isinstance(value, str):
            name: Any = value
        elif isinstance(value, dict):
            name = value.get("type") or value.get("name") or value.get("id")
        else:
            name = None
        if isinstance(name, str) and name:
            out.add(name)
    return frozenset(out)


def parse_entry(raw: dict[str, Any], kind: str | None = None) -> ModelInfo:
    arch = raw.get("architecture") or {}
    top = raw.get("top_provider") or {}
    pricing = raw.get("pricing") or {}
    return ModelInfo(
        id=str(raw["id"]),
        name=str(raw.get("name") or raw["id"]),
        kind=str(kind or raw.get("kind") or "chat"),
        context_length=int(raw.get("context_length") or top.get("context_length") or 8192),
        max_output=int(raw["max_completion_tokens"])
        if raw.get("max_completion_tokens")
        else (int(top["max_completion_tokens"]) if top.get("max_completion_tokens") else None),
        input_modalities=_names(raw.get("input_modalities"))
        or _names(arch.get("input_modalities"))
        or frozenset({"text"}),
        output_modalities=_names(raw.get("output_modalities"))
        or _names(arch.get("output_modalities"))
        or frozenset({"text"}),
        prompt_price=_price(pricing.get("prompt")),
        completion_price=_price(pricing.get("completion")),
        parameters=_names(raw.get("supported_parameters")),
        expires=_date(raw.get("expiration_date")),
    )


@dataclass(slots=True)
class Catalog:
    models: dict[str, ModelInfo] = field(default_factory=dict)
    fetched_at: datetime | None = None
    source: str = "empty"

    def __len__(self) -> int:
        return len(self.models)

    def age_hours(self) -> float | None:
        if self.fetched_at is None or self.source == "seed":
            return None
        return (datetime.now(UTC) - self.fetched_at).total_seconds() / 3600

    def get(self, model_id: str) -> ModelInfo | None:
        return self.models.get(model_id)

    def chat(self) -> list[ModelInfo]:
        return [m for m in self.models.values() if m.kind == "chat"]

    def embedding(self) -> list[ModelInfo]:
        return [m for m in self.models.values() if m.kind == "embedding"]

    def add(self, models: Iterable[ModelInfo]) -> None:
        for model in models:
            self.models[model.id] = model

    @classmethod
    def from_payload(cls, payload: dict[str, Any], *, source: str) -> Catalog:
        models = parse_entries(payload.get("models"))
        fetched = payload.get("fetched_at")
        return cls(
            {m.id: m for m in models},
            datetime.fromisoformat(fetched) if fetched else None,
            source,
        )

    @classmethod
    def seed(cls, path: str | None = None) -> Catalog:
        target = Path(path) if path else SEED
        if not target.exists():
            log.warning("ai.catalog_seed_missing", path=str(target))
            return cls()
        return cls.from_payload(json.loads(target.read_text(encoding="utf-8")), source="seed")


def parse_entries(entries: Any, kind: str | None = None) -> list[ModelInfo]:
    """Every entry that parses; one malformed model is logged and left out, not fatal."""
    out = []
    for raw in entries or ():
        try:
            out.append(parse_entry(raw, kind))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            model = raw.get("id") if isinstance(raw, dict) else None
            log.warning("ai.catalog_entry_skipped", model=model, error=str(exc)[:200])
    return out


async def fetch_openrouter(http: httpx.AsyncClient, base_url: str) -> Catalog:
    """Read the live catalog (no key needed). Raises httpx errors to the caller."""
    base = base_url.rstrip("/")
    chat = await http.get(f"{base}/models", timeout=30)
    chat.raise_for_status()
    models = parse_entries(chat.json().get("data"), "chat")
    try:
        embeds = await http.get(f"{base}/embeddings/models", timeout=30)
        embeds.raise_for_status()
        models += parse_entries(embeds.json().get("data"), "embedding")
    except httpx.HTTPError as exc:
        log.warning("ai.catalog_embeddings_unavailable", error=str(exc)[:200])
    if not models:
        raise httpx.HTTPError("the OpenRouter catalog is empty")
    return Catalog({m.id: m for m in models}, datetime.now(UTC), "openrouter")


def _row(model: ModelInfo, now: datetime) -> dict[str, Any]:
    return {
        "id": model.id,
        "name": model.name[:200],
        "kind": model.kind,
        "provider": model.provider,
        "context_length": model.context_length,
        "max_output": model.max_output,
        "input_modalities": sorted(model.input_modalities),
        "output_modalities": sorted(model.output_modalities),
        "prompt_price": model.prompt_price,
        "completion_price": model.completion_price,
        "parameters": sorted(model.parameters),
        "expires_on": model.expires,
        "free": model.free,
        "active": True,
        "synced_at": now,
    }


async def persist(session: AsyncSession, catalog: Catalog) -> int:
    now = datetime.now(UTC)
    rows = [_row(m, now) for m in catalog.models.values() if m.provider == "openrouter"]
    for start in range(0, len(rows), 200):
        batch = rows[start : start + 200]
        stmt = insert(AiModel).values(batch)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[AiModel.id],
                set_={k: stmt.excluded[k] for k in batch[0] if k != "id"},
            )
        )
    await session.execute(
        update(AiModel)
        .where(AiModel.id.not_in(list(catalog.models)), AiModel.active.is_(True))
        .values(active=False)
    )
    return len(rows)


async def load(session: AsyncSession) -> Catalog:
    rows = (await session.scalars(select(AiModel).where(AiModel.active.is_(True)))).all()
    models = [
        ModelInfo(
            id=r.id,
            name=r.name,
            kind=r.kind,
            provider=r.provider,
            context_length=r.context_length,
            max_output=r.max_output,
            input_modalities=frozenset(r.input_modalities),
            output_modalities=frozenset(r.output_modalities),
            prompt_price=r.prompt_price,
            completion_price=r.completion_price,
            parameters=frozenset(r.parameters),
            expires=r.expires_on,
        )
        for r in rows
    ]
    newest = max((r.synced_at for r in rows), default=None)
    return Catalog({m.id: m for m in models}, newest, "database")


async def sync(
    sessionmaker: async_sessionmaker[AsyncSession],
    http: httpx.AsyncClient,
    base_url: str,
    *,
    lock: int | None = None,
) -> Catalog:
    """Fetch the live catalog and persist it; the caller swaps it into the router.

    With ``lock``, the rows are written under a transaction-scoped advisory lock (safe behind a
    transaction-mode pooler); a replica that finds it taken leaves the writing to its holder."""
    catalog = await fetch_openrouter(http, base_url)
    async with sessionmaker() as session, session.begin():
        if lock is not None and not await session.scalar(
            text("SELECT pg_try_advisory_xact_lock(:id)"), {"id": lock}
        ):
            log.info("ai.catalog_sync_skipped", reason="another replica is writing it")
            return catalog
        count = await persist(session, catalog)
    log.info("ai.catalog_synced", models=count)
    return catalog
