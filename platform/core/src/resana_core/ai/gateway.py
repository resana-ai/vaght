"""Budgets, metering and the call log around the router.

Every model call made for a product passes here: the org × product budget is checked first
(``402 ai_budget_exceeded`` and one ``core.ai.budget_exceeded`` event per period), usage is
metered to billing (``ai_requests``, ``ai_tokens``, ``ai_cost_microusd``) and the call is logged in
``platform.ai_calls`` with its route, model, attempts and the number of masked values. No database
transaction is held open while a model is thinking.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from resana_core import outbox
from resana_core.ai import metrics
from resana_core.ai.config import AiLayerSettings
from resana_core.ai.router import (
    AiInvalidOutputError,
    AiRequestError,
    AiUnavailableError,
    ChatRequest,
    ChatResult,
    ModelRouter,
    Usage,
)
from resana_core.errors import ProblemError
from resana_core.kit.ids import new_id
from resana_core.models import AiCall, IdempotencyRecord
from resana_core.services import billing

log = structlog.get_logger(__name__)

LIMIT_KEYS = {
    "ai_requests": "ai_requests_month",
    "ai_tokens": "ai_tokens_month",
    "ai_cost_microusd": "ai_cost_microusd_month",
}


@dataclass(slots=True)
class Budget:
    limits: dict[str, int]
    used: dict[str, int]

    def exceeded(self) -> str | None:
        for unit, cap in self.limits.items():
            if self.used.get(unit, 0) >= cap:
                return unit
        return None

    def remaining(self) -> dict[str, int]:
        return {unit: max(0, cap - self.used.get(unit, 0)) for unit, cap in self.limits.items()}


def problem_for(exc: Exception) -> ProblemError:
    if isinstance(exc, AiInvalidOutputError):
        return ProblemError(
            502,
            "ai_invalid_output",
            "the model's answer did not match the required schema",
            errors=exc.errors[:8],
        )
    if isinstance(exc, AiRequestError):
        return ProblemError(422, "validation_error", str(exc))
    retry = getattr(exc, "retry_after", None)
    extra = {"retry_after": retry} if retry else {}
    return ProblemError(503, "ai_unavailable", "the AI service is not available right now", **extra)


class AiGateway:
    def __init__(
        self,
        router: ModelRouter,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: AiLayerSettings,
    ) -> None:
        self.router = router
        self._sessionmaker = sessionmaker
        self._settings = settings

    async def budget(self, session: AsyncSession, org_id: str, product: str) -> Budget:
        limits: dict[str, int] = {}
        for unit, key in LIMIT_KEYS.items():
            try:
                value = await billing.limit(session, org_id, product, key)
            except ProblemError:
                value = None
            if value is not None:
                limits[unit] = int(value)
        if "ai_tokens" not in limits and self._settings.ai_default_monthly_tokens is not None:
            limits["ai_tokens"] = self._settings.ai_default_monthly_tokens
        if "ai_cost_microusd" not in limits and self._settings.ai_default_monthly_usd is not None:
            limits["ai_cost_microusd"] = int(self._settings.ai_default_monthly_usd * 1_000_000)
        used = await billing.usage(session, org_id, product) if limits else {}
        return Budget(limits, used)

    async def ensure_budget(self, org_id: str | None, product: str) -> None:
        if not org_id:
            return
        async with self._sessionmaker() as session, session.begin():
            budget = await self.budget(session, org_id, product)
            unit = budget.exceeded()
            if unit is None:
                return
            period = billing.period_of()
            marker = (f"ai-budget:{product}", f"{org_id}:{period}:{unit}")
            if await session.get(IdempotencyRecord, marker) is None:
                session.add(
                    IdempotencyRecord(
                        scope=marker[0],
                        key=marker[1],
                        status_code=402,
                        response={"unit": unit},
                        created_at=datetime.now(UTC),
                    )
                )
                await outbox.emit(
                    session,
                    "core.ai.budget_exceeded",
                    key=f"{org_id}:{product}",
                    org_id=org_id,
                    data={
                        "org_id": org_id,
                        "product": product,
                        "unit": unit,
                        "limit": budget.limits[unit],
                        "period": period,
                    },
                )
        metrics.AI_BUDGET_REJECTED.labels(product).inc()
        raise ProblemError(
            402,
            "ai_budget_exceeded",
            "the AI budget of this organization for this product is used up for this month",
            unit=unit,
            limit=budget.limits[unit],
        )

    async def _log(
        self,
        *,
        request: ChatRequest | None,
        product: str,
        org_id: str | None,
        operation: str,
        status: str,
        model: str = "",
        provider: str = "",
        route: str | None = None,
        usage: Usage | None = None,
        latency_ms: int = 0,
        attempts: list[str] | None = None,
        cached: bool = False,
        masked: int = 0,
        error: str | None = None,
        prompt_version: int | None = None,
    ) -> str:
        usage = usage or Usage()
        call_id = new_id("aic")
        async with self._sessionmaker() as session, session.begin():
            session.add(
                AiCall(
                    id=call_id,
                    org_id=org_id,
                    product=product,
                    prompt_id=request.prompt_id if request else None,
                    prompt_version=prompt_version,
                    provider=provider[:40],
                    model=model[:120],
                    status=status,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    latency_ms=latency_ms,
                    cost_usd=round(usage.cost_usd, 8),
                    masked_entities=masked,
                    error=error[:2000] if error else None,
                    created_at=datetime.now(UTC),
                    operation=operation,
                    route=route,
                    run_id=request.run_id if request else None,
                    cached=cached,
                    attempts=[a[:300] for a in (attempts or [])][:12],
                )
            )
            if org_id and status == "ok" and not cached:
                await self._meter(session, org_id, product, usage)
        return call_id

    async def _meter(self, session: AsyncSession, org_id: str, product: str, usage: Usage) -> None:
        for unit, quantity in (
            ("ai_requests", 1),
            ("ai_tokens", usage.total),
            ("ai_cost_microusd", round(usage.cost_usd * 1_000_000)),
        ):
            if quantity <= 0:
                continue
            try:
                await billing.record_usage(
                    session, org_id=org_id, product=product, unit=unit, quantity=quantity, key=None
                )
            except ProblemError as exc:
                log.warning("ai.metering_failed", product=product, unit=unit, error=exc.code)

    async def chat(
        self, request: ChatRequest, *, operation: str = "chat", prompt_version: int | None = None
    ) -> tuple[ChatResult, str]:
        """Run one call through the router. Raises ProblemError (402/422/502/503) on failure."""
        await self.ensure_budget(request.org_id, request.product)
        try:
            result = await self.router.chat(request)
        except (AiUnavailableError, AiInvalidOutputError, AiRequestError) as exc:
            await self._log(
                request=request,
                product=request.product,
                org_id=request.org_id,
                operation=operation,
                status="invalid" if isinstance(exc, AiInvalidOutputError) else "unavailable",
                route=request.route,
                attempts=getattr(exc, "attempts", None),
                error=str(exc),
                prompt_version=prompt_version,
            )
            log.warning(
                "ai.call_failed",
                product=request.product,
                route=request.route,
                attempts=getattr(exc, "attempts", None),
            )
            raise problem_for(exc) from exc
        call_id = await self._log(
            request=request,
            product=request.product,
            org_id=request.org_id,
            operation=operation,
            status="ok",
            model=result.model,
            provider=result.provider,
            route=result.route,
            usage=result.usage,
            latency_ms=result.latency_ms,
            attempts=result.attempts,
            cached=result.cached,
            masked=result.masked_entities,
            prompt_version=prompt_version,
        )
        return result, call_id

    async def stream(self, request: ChatRequest) -> AsyncIterator[dict[str, Any]]:
        """Budget first, then the router's chunks; metering happens when the stream ends."""
        await self.ensure_budget(request.org_id, request.product)

        async def chunks() -> AsyncIterator[dict[str, Any]]:
            summary: dict[str, Any] | None = None
            try:
                async for chunk in self.router.stream(request):
                    if chunk.get("object") == "resana.stream.summary":
                        summary = chunk
                        continue
                    yield chunk
            except (AiUnavailableError, AiRequestError) as exc:
                await self._log(
                    request=request,
                    product=request.product,
                    org_id=request.org_id,
                    operation="stream",
                    status="unavailable",
                    route=request.route,
                    attempts=getattr(exc, "attempts", None),
                    error=str(exc),
                )
                raise
            if summary is not None:
                usage = summary["usage"]
                await self._log(
                    request=request,
                    product=request.product,
                    org_id=request.org_id,
                    operation="stream",
                    status="ok",
                    model=str(summary["model"]),
                    provider=str(summary.get("provider") or ""),
                    route=summary.get("route"),
                    usage=Usage(usage["input_tokens"], usage["output_tokens"], usage["cost_usd"]),
                    latency_ms=int(summary.get("latency_ms") or 0),
                    attempts=summary.get("attempts"),
                    masked=int(summary.get("masked_entities") or 0),
                )

        return chunks()

    async def embed(
        self, texts: list[str], *, product: str, org_id: str | None, model: str | None = None
    ) -> tuple[str, list[list[float]], Usage]:
        await self.ensure_budget(org_id, product)
        try:
            model_id, vectors, usage = await self.router.embed(
                texts, model=model, product=product, org_id=org_id
            )
        except (AiUnavailableError, AiRequestError) as exc:
            await self._log(
                request=None,
                product=product,
                org_id=org_id,
                operation="embed",
                status="unavailable",
                route="embed",
                attempts=getattr(exc, "attempts", None),
                error=str(exc),
            )
            raise problem_for(exc) from exc
        await self._log(
            request=None,
            product=product,
            org_id=org_id,
            operation="embed",
            status="ok",
            model=model_id,
            provider="openrouter",
            route="embed",
            usage=usage,
        )
        return model_id, vectors, usage

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str | None,
        language: str,
        hint: str | None,
        product: str,
        org_id: str | None,
    ) -> tuple[str, str]:
        if len(audio) > self._settings.ai_max_audio_bytes:
            raise ProblemError(413, "too_large", "the audio file is too large")
        await self.ensure_budget(org_id, product)
        try:
            text, model, usage = await self.router.transcribe(
                audio,
                filename=filename,
                content_type=content_type,
                language=language,
                hint=hint,
                product=product,
                org_id=org_id,
            )
        except (AiUnavailableError, AiRequestError, AiInvalidOutputError) as exc:
            await self._log(
                request=None,
                product=product,
                org_id=org_id,
                operation="transcribe",
                status="unavailable",
                error=str(exc),
            )
            raise problem_for(exc) from exc
        await self._log(
            request=None,
            product=product,
            org_id=org_id,
            operation="transcribe",
            status="ok",
            model=model,
            usage=usage,
        )
        return text, model
