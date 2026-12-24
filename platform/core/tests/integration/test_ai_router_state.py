"""Router health on real Valkey: EWMA stats, circuit breakers with provider reset times,
half-open probes and the temperature-0 cache; failures come from real endpoints (OpenRouter
refusing a key, a port nobody listens on)."""

import asyncio
import time
from collections.abc import AsyncIterator

import httpx
import pytest
from harness import free_port
from pydantic import SecretStr

from resana_core.ai.catalog import Catalog
from resana_core.ai.config import AiLayerSettings
from resana_core.ai.router import (
    AiUnavailableError,
    ChatRequest,
    Failure,
    ModelRouter,
    classify_status,
    static_models,
)
from resana_core.ai.state import ValkeyState
from resana_core.settings import LlmModel, LlmProvider

pytestmark = pytest.mark.integration


def _own_db(valkey: str) -> str:
    """A Valkey database of its own, so breakers opened here never reach the running Core's."""
    return valkey.rsplit("/", 1)[0] + "/1"


@pytest.fixture
async def router(valkey: str) -> AsyncIterator[ModelRouter]:
    state = ValkeyState(_own_db(valkey))
    await state._redis.flushdb()
    settings = AiLayerSettings(ai_breaker_failures=2, ai_breaker_cooldown_seconds=1)
    async with httpx.AsyncClient() as http:
        yield ModelRouter(settings, http, state, Catalog.seed())
    await state.close()


async def test_latency_and_success_are_tracked_as_ewma(router: ModelRouter) -> None:
    model = "probe/model-a"
    for latency in (1000, 1000, 1000):
        await router.state.observe(model, latency_ms=latency, ok=True, ttft_ms=200, alpha=0.5)
    await router.state.observe(model, latency_ms=3000, ok=False, ttft_ms=None, alpha=0.5)
    stats = await router.state.stats([model, "probe/unknown"])
    assert stats[model].samples == 4
    assert stats[model].latency_ms == pytest.approx(1000)  # failures do not skew latency
    assert stats[model].success == pytest.approx(0.5)
    assert stats[model].ttft_ms == pytest.approx(200)
    assert stats["probe/unknown"].samples == 0


async def test_a_rate_limit_opens_the_breaker_until_the_providers_reset(
    router: ModelRouter,
) -> None:
    model = router.catalog.chat()[0]
    reset = time.time() + 2
    failure = classify_status(
        429, {"x-ratelimit-reset": str(int(reset * 1000))}, "Rate limit exceeded", 60
    )
    assert await router.admit(model)
    await router.trip(model, failure)
    breaker = await router.state.breaker(model.id)
    assert breaker.state == "open"
    assert breaker.open_until == pytest.approx(reset, abs=1)
    assert not await router.admit(model)
    await asyncio.sleep(2.1)
    assert await router.admit(model)  # half-open: one probe goes through
    assert not await router.admit(model)  # ... and only one
    await router.recover(model)
    assert (await router.state.breaker(model.id)).state == "closed"
    assert await router.admit(model)


async def test_daily_quota_exhaustion_closes_the_whole_provider(router: ModelRouter) -> None:
    a, b = router.catalog.chat()[:2]
    failure = Failure(
        "rate_limited", "Rate limit exceeded: free-models-per-day", time.time() + 7200
    )
    await router.trip(a, failure)
    assert (await router.state.breaker("provider:openrouter")).state == "open"
    assert not await router.admit(b)


async def test_server_errors_open_after_consecutive_failures_with_backoff(
    router: ModelRouter,
) -> None:
    model = router.catalog.chat()[3]
    await router.trip(model, Failure("server", "HTTP 502"))
    assert (await router.state.breaker(model.id)).state == "closed"
    assert await router.admit(model)
    await router.trip(model, Failure("server", "HTTP 502"))
    first = await router.state.breaker(model.id)
    assert first.state == "open"
    await router.trip(model, Failure("server", "HTTP 502"))
    second = await router.state.breaker(model.id)
    assert second.open_until - time.time() > first.open_until - time.time()
    await router.trip(model, Failure("bad_request", "HTTP 400"))
    assert (await router.state.breaker(model.id)).failures == second.failures


async def test_observed_stats_change_the_candidate_order(router: ModelRouter) -> None:
    request = ChatRequest(messages=[{"role": "user", "content": "hi"}], route="fast")
    ranked = router.rank(request, {})
    if len(ranked) < 2:
        pytest.skip("the catalog has fewer than two fast candidates")
    first, second = ranked[0], ranked[1]
    for _ in range(5):
        await router.state.observe(first.id, latency_ms=30_000, ok=False, ttft_ms=None, alpha=0.5)
        await router.state.observe(second.id, latency_ms=300, ok=True, ttft_ms=120, alpha=0.5)
    stats = await router.state.stats([m.id for m in ranked])
    reordered = router.rank(request, stats)
    assert reordered.index(second) < reordered.index(first)


async def test_the_response_cache_round_trips(router: ModelRouter) -> None:
    await router.state.cache_set("k", {"message": {"role": "assistant", "content": "سلام"}}, 5)
    assert (await router.state.cache_get("k")) == {
        "message": {"role": "assistant", "content": "سلام"}
    }
    assert await router.state.cache_get("missing") is None


async def test_a_rejected_key_closes_openrouter_after_one_request(valkey: str) -> None:
    state = ValkeyState(_own_db(valkey))
    await state._redis.flushdb()
    settings = AiLayerSettings(ai_openrouter_api_key=SecretStr("rejected-by-openrouter"))
    request = ChatRequest(messages=[{"role": "user", "content": "hi"}], route="fast")
    async with httpx.AsyncClient() as http:
        router = ModelRouter(settings, http, state, Catalog.seed())
        with pytest.raises(AiUnavailableError) as first:
            await router.chat(request)
        assert len(first.value.attempts) == 1  # an auth failure stops the loop at once
        assert ": auth:" in first.value.attempts[0]
        with pytest.raises(AiUnavailableError) as second:
            await router.chat(request)
        assert all(a.endswith("circuit open") for a in second.value.attempts)
    await state.close()


async def test_an_unreachable_self_hosted_model_is_reported_and_cooled_down(valkey: str) -> None:
    state = ValkeyState(_own_db(valkey))
    await state._redis.flushdb()
    provider = LlmProvider(
        name="local",
        base_url=f"http://127.0.0.1:{free_port()}/v1",
        models=[LlmModel(id="local-model")],
        external=False,
    )
    settings = AiLayerSettings(ai_breaker_failures=2)
    request = ChatRequest(messages=[{"role": "user", "content": "hi"}], model="local-model")
    async with httpx.AsyncClient() as http:
        router = ModelRouter(
            settings, http, state, Catalog(), static=static_models([provider], None)
        )
        for _ in range(2):
            with pytest.raises(AiUnavailableError) as failed:
                await router.chat(request)
            assert ": network:" in failed.value.attempts[0]
        with pytest.raises(AiUnavailableError) as cooled:
            await router.chat(request)
        assert cooled.value.attempts == ["local-model: circuit open"]
    await state.close()
