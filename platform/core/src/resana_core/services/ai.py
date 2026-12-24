"""Prompts registered by products, run through the model router, and evidence-based matching.

A product registers a prompt (``PUT /platform/v1/ai/prompts/{id}``) and runs it by id; Core renders
it, masks personal data, routes it (``params.route``, default ``smart``), validates the answer
against the prompt's output schema with one corrective retry, meters it and logs it.
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

import structlog
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.ai.pii import Masker
from resana_core.ai.router import ChatRequest
from resana_core.errors import ProblemError, forbidden, invalid, not_found
from resana_core.kit.jalali import to_jalali
from resana_core.kit.text import normalize_fa, to_ascii_digits
from resana_core.models import PromptVersion
from resana_core.providers.embeddings import EmbeddingUnavailableError, cosine
from resana_core.runtime import Runtime

__all__ = ["Masker", "active_prompt", "match_score", "register_prompt", "run_prompt"]

log = structlog.get_logger(__name__)

_ENV = SandboxedEnvironment(
    undefined=StrictUndefined, autoescape=False, trim_blocks=True, lstrip_blocks=True
)
_ENV.filters["tojson"] = lambda value: json.dumps(value, ensure_ascii=False, indent=2)
_ENV.filters["numbered"] = lambda lines, prefix="L": "\n".join(
    f"{prefix}{index}: {line}" for index, line in enumerate(lines, start=1)
)


def digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


async def register_prompt(
    session: AsyncSession, *, product: str, prompt_id: str, spec: dict[str, Any], registered_by: str
) -> PromptVersion:
    if not prompt_id.startswith(f"prompts/{product}/"):
        raise forbidden(f"{product} can only register prompts under prompts/{product}/")
    for key in ("title", "system", "user", "output_schema"):
        if key not in spec:
            raise invalid(f"prompt spec is missing {key}")
    try:
        _ENV.from_string(str(spec["user"]))
        _ENV.from_string(str(spec["system"]))
    except Exception as exc:
        raise invalid(f"template error: {exc}") from exc
    body = {
        "system": str(spec["system"]),
        "user": str(spec["user"]),
        "schema": spec["output_schema"],
        "params": spec.get("params") or {},
    }
    fingerprint = digest(body)
    existing = await session.scalar(
        select(PromptVersion).where(
            PromptVersion.prompt_id == prompt_id, PromptVersion.digest == fingerprint
        )
    )
    if existing is not None:
        return existing
    latest = await session.scalar(
        select(func.max(PromptVersion.version)).where(PromptVersion.prompt_id == prompt_id)
    )
    version = PromptVersion(
        prompt_id=prompt_id,
        version=int(latest or 0) + 1,
        product=product,
        digest=fingerprint,
        title=str(spec["title"])[:200],
        system=body["system"],
        user_template=body["user"],
        output_schema=dict(spec["output_schema"]),
        params=dict(body["params"]),
        active=True,
        created_at=datetime.now(UTC),
        registered_by=registered_by,
    )
    session.add(version)
    await session.flush()
    return version


async def active_prompt(session: AsyncSession, prompt_id: str) -> PromptVersion:
    version = await session.scalar(
        select(PromptVersion)
        .where(PromptVersion.prompt_id == prompt_id, PromptVersion.active.is_(True))
        .order_by(PromptVersion.version.desc())
        .limit(1)
    )
    if version is None:
        raise not_found(f"prompt {prompt_id}")
    return version


def render_prompt(
    system: str,
    user_template: str,
    payload: dict[str, Any],
    locale: str,
    *,
    now: datetime | None = None,
) -> tuple[str, str]:
    moment = now or datetime.now(UTC)
    context = {
        "input": payload,
        "variables": payload,
        "locale": locale,
        "language": "Persian" if locale == "fa" else "English",
        "today": moment.date().isoformat(),
        "today_jalali": str(to_jalali(moment)),
    }
    try:
        return (
            _ENV.from_string(system).render(**context),
            _ENV.from_string(user_template).render(**context),
        )
    except Exception as exc:
        raise invalid(f"the input does not fit the prompt template: {exc}") from exc


def schema_format(prompt_id: str, schema: dict[str, Any]) -> dict[str, Any]:
    name = re.sub(r"[^A-Za-z0-9_]", "_", prompt_id.rsplit("/", 1)[-1])[:60] or "answer"
    return {"type": "json_schema", "json_schema": {"name": name, "strict": False, "schema": schema}}


async def run_prompt(
    rt: Runtime,
    *,
    prompt_id: str,
    payload: dict[str, Any],
    product: str,
    org_id: str | None,
    locale: str,
    messages: list[dict[str, Any]] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run a registered prompt. ``messages`` (Niroo's chat turns) follow the rendered prompt.

    Uses its own short sessions: no transaction stays open while the model answers.
    """
    if not rt.llm.configured:
        raise ProblemError(503, "ai_unavailable", "no language model is configured")
    async with rt.sessionmaker() as session:
        version = await active_prompt(session, prompt_id)
    system, user = render_prompt(version.system, version.user_template, payload, locale)
    params = version.params or {}
    conversation: list[dict[str, Any]] = [{"role": "system", "content": system}]
    if user.strip():
        conversation.append({"role": "user", "content": user})
    for turn in messages or []:
        role = str(turn.get("role") or "user")
        if role not in ("user", "assistant", "system"):
            continue
        conversation.append({"role": role, "content": turn.get("content") or ""})
    request = ChatRequest(
        messages=conversation,
        route=str(params.get("route") or "smart"),
        response_format=schema_format(prompt_id, version.output_schema),
        temperature=float(params.get("temperature", 0.0)),
        max_tokens=int(params.get("max_tokens", 2048)),
        product=product,
        org_id=org_id,
        prompt_id=prompt_id,
        run_id=run_id,
        mask_pii=bool(params.get("mask_pii", True)) and rt.settings.ai_pii_masking,
    )
    result, call_id = await rt.ai.gateway.chat(
        request, operation="prompt", prompt_version=version.version
    )
    output = result.parsed if result.parsed is not None else {}
    return {
        "output": output,
        "model": result.model,
        "model_version": f"{result.provider}/{result.model}",
        "prompt_version": f"{prompt_id}@{version.version}",
        "route": result.route,
        "usage": {
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "cost_usd": round(result.usage.cost_usd, 8),
        },
        "call_id": call_id,
    }


_TOKEN = re.compile(r"[\w؀-ۿ+#.]+")
STOPWORDS = frozenset(
    [
        "و",
        "در",
        "به",
        "از",
        "با",
        "که",
        "را",
        "این",
        "آن",
        "برای",
        "یا",
        "تا",
        "هم",
        "بر",
        "است",
        "هست",
        "می",
        "شود",
        "کار",
        "تجربه",
        "سال",
        "سابقه",
        "دست",
        "کم",
        "حداقل",
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "in",
        "on",
        "for",
        "with",
        "to",
        "at",
        "by",
        "is",
        "are",
        "be",
        "experience",
        "years",
        "year",
        "least",
    ]
)


def _tokens(text: str) -> set[str]:
    normalized = normalize_fa(to_ascii_digits(text)).lower()
    return {t.strip(".") for t in _TOKEN.findall(normalized) if len(t) > 1 and t not in STOPWORDS}


def _chunks(text: str) -> list[str]:
    parts = [p.strip(" -•*\t") for p in re.split(r"[\n؛;]|(?<=[.!؟?])\s+", text)]
    return [p for p in parts if len(p) >= 8][:300]


async def match_score(
    rt: Runtime,
    *,
    criteria: list[dict[str, Any]],
    text: str,
    product: str = "core",
    org_id: str | None = None,
) -> dict[str, Any]:
    if not criteria:
        return {"score": 0.0, "explanation": [], "method": "none"}
    chunks = _chunks(text)
    explanation: list[dict[str, Any]] = []
    method = "lexical"
    best: list[tuple[float, str | None]] = []
    if rt.llm.embeddings_configured and chunks:
        try:
            model, vectors, _ = await rt.ai.gateway.embed(
                [str(c.get("text") or "") for c in criteria] + chunks,
                product=product,
                org_id=org_id,
            )
        except EmbeddingUnavailableError, ProblemError:
            vectors = []
        if vectors:
            method = f"embedding:{model}"
            crit_vectors, chunk_vectors = vectors[: len(criteria)], vectors[len(criteria) :]
            for vector in crit_vectors:
                scored = [
                    (cosine(vector, other), chunks[i]) for i, other in enumerate(chunk_vectors)
                ]
                similarity, quote = max(scored, key=lambda item: item[0])
                best.append((similarity, quote))
    if not best:
        words = _tokens(text)
        for criterion in criteria:
            wanted = _tokens(str(criterion.get("text") or ""))
            share = len(wanted & words) / len(wanted) if wanted else 0.0
            closest = next((c for c in chunks if _tokens(c) & wanted), None)
            best.append((share, closest))
    floor = rt.settings.ai_match_similarity_floor
    span = max(0.05, rt.settings.ai_match_similarity_full - floor)
    total = 0.0
    weights = 0.0
    for criterion, (similarity, evidence) in zip(criteria, best, strict=True):
        weight = float(criterion.get("weight") or 1)
        share = (
            max(0.0, min(1.0, (similarity - floor) / span))
            if method.startswith("embedding")
            else similarity
        )
        total += share * weight
        weights += weight
        explanation.append(
            {
                "criterion_id": criterion.get("criterion_id"),
                "share": round(share, 3),
                "similarity": round(similarity, 3),
                "closest_text": evidence,
            }
        )
    return {
        "score": round(total / weights, 3) if weights else 0.0,
        "explanation": explanation,
        "method": method,
    }
