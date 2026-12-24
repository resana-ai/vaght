"""Routing rules over the captured OpenRouter catalog snapshot (pure functions, no network)."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr, ValidationError

from resana_core.ai.catalog import SEED, Catalog
from resana_core.ai.config import AiLayerSettings, default_routes
from resana_core.ai.router import (
    ChatRequest,
    RouteSpec,
    allowed,
    classify_status,
    fits,
    parse_json_answer,
    reset_at,
    score,
)
from resana_core.ai.state import ModelStats
from resana_core.api.v1_ai import prompt_path
from resana_core.services.ai import render_prompt
from resana_core.settings import Settings

SPECS = {name: RouteSpec(name=name, **spec.model_dump()) for name, spec in default_routes().items()}


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.seed()


def test_the_seed_is_a_dated_capture_of_the_real_catalog(catalog: Catalog) -> None:
    assert SEED.exists()
    assert catalog.source == "seed"
    assert catalog.fetched_at is not None
    assert catalog.fetched_at < datetime.now(UTC)
    assert len(catalog.chat()) > 100
    assert catalog.embedding()
    assert any(m.free for m in catalog.chat())
    assert any(not m.free for m in catalog.chat())


def test_free_only_policy_deny_and_allow_lists(catalog: Catalog) -> None:
    settings = AiLayerSettings()
    paid = next(m for m in catalog.chat() if not m.free and not m.expired())
    free = next(m for m in catalog.chat() if m.free and not m.expired())
    assert allowed(settings, paid) == (False, "not a free model (CORE_AI_FREE_MODELS_ONLY)")
    assert allowed(settings, free) == (True, "")
    assert allowed(AiLayerSettings(ai_free_models_only=False), paid)[0]
    assert not allowed(AiLayerSettings(ai_model_deny=[free.id.split("/")[0] + "/*"]), free)[0]
    assert not allowed(AiLayerSettings(ai_model_allow=["nobody/*"]), free)[0]
    retired = next((m for m in catalog.chat() if m.expires), None)
    if retired is not None and retired.expires is not None:
        assert retired.expired(retired.expires + timedelta(days=1))
        assert not retired.expired(retired.expires - timedelta(days=1))


def test_routes_only_offer_models_that_can_serve_the_request(catalog: Catalog) -> None:
    settings = AiLayerSettings()
    pool = [m for m in catalog.chat() if allowed(settings, m)[0]]
    image = {
        "role": "user",
        "content": [
            {"type": "text", "text": "what is in this picture?"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ],
    }
    vision = [m for m in pool if fits(m, ChatRequest(messages=[image]), SPECS["vision"])]
    assert vision
    assert all(m.vision for m in vision)
    tools = [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}]
    with_tools = [m for m in pool if fits(m, ChatRequest(messages=[], tools=tools), SPECS["smart"])]
    assert with_tools
    assert all(m.tools for m in with_tools)
    long = [m for m in pool if fits(m, ChatRequest(messages=[]), SPECS["long_context"])]
    assert all(m.context_length >= 200_000 for m in long)
    reasoning = [m for m in pool if fits(m, ChatRequest(messages=[]), SPECS["reasoning"])]
    assert all(m.reasoning for m in reasoning)
    huge = ChatRequest(messages=[{"role": "user", "content": "x" * 3_000_000}])
    assert not [m for m in pool if fits(m, huge, SPECS["smart"]) and m.context_length < 1_000_000]


def test_observed_latency_and_failures_reorder_candidates(catalog: Catalog) -> None:
    settings = AiLayerSettings()
    request = ChatRequest(messages=[{"role": "user", "content": "hi"}])
    pool = [
        m for m in catalog.chat() if allowed(settings, m)[0] and fits(m, request, SPECS["fast"])
    ]
    a, b = pool[0], pool[1]
    quick = ModelStats(latency_ms=400, success=0.99, ttft_ms=250, samples=50)
    slow = ModelStats(latency_ms=20_000, success=0.99, ttft_ms=9_000, samples=50)
    failing = ModelStats(latency_ms=400, success=0.2, ttft_ms=250, samples=50)
    assert score(settings, a, quick, SPECS["fast"], request) > score(
        settings, a, slow, SPECS["fast"], request
    )
    assert score(settings, a, quick, SPECS["fast"], request) > score(
        settings, a, failing, SPECS["fast"], request
    )
    # latency matters more on fast than on smart
    fast_ratio = score(settings, b, quick, SPECS["fast"], request) / score(
        settings, b, slow, SPECS["fast"], request
    )
    smart_ratio = score(settings, b, quick, SPECS["smart"], request) / score(
        settings, b, slow, SPECS["smart"], request
    )
    assert fast_ratio > smart_ratio > 1
    pinned = AiLayerSettings(ai_route_models={"fast": [b.id]})
    assert score(pinned, b, quick, SPECS["fast"], request) > score(
        pinned, a, quick, SPECS["fast"], request
    )


def test_priors_come_from_catalog_data_and_operator_overrides(catalog: Catalog) -> None:
    models = catalog.chat()
    assert all(0.2 <= m.prior() <= 0.95 for m in models)
    model = models[0]
    assert model.prior({model.id: 0.33}) == 0.33
    assert model.prior({model.id.split("/")[0] + "/*": 1.5}) == 1.0


def test_rate_limit_resets_are_read_from_headers() -> None:
    now = 1_800_000_000.0
    assert reset_at({"x-ratelimit-reset": str(int((now + 120) * 1000))}, 60, now) == now + 120
    assert reset_at({"x-ratelimit-reset": str(now + 30)}, 60, now) == now + 30
    assert reset_at({"retry-after": "15"}, 60, now) == now + 15
    assert reset_at({"x-ratelimit-reset": "garbage"}, 60, now) == now + 60
    assert reset_at({"retry-after": str(10 * 86_400)}, 60, now) == now + 86_400
    failure = classify_status(
        429, {"retry-after": "5"}, "Rate limit exceeded: free-models-per-day", 60
    )
    assert failure.kind == "rate_limited"
    assert failure.reset_at is not None
    assert classify_status(404, {}, "No endpoints found", 60).kind == "not_found"
    assert (
        classify_status(404, {}, "No endpoints found that support tool use", 60).kind
        == "bad_request"
    )
    assert classify_status(401, {}, "", 60).kind == "auth"
    assert classify_status(402, {}, "", 60).kind == "payment"
    assert classify_status(422, {}, "", 60).kind == "bad_request"
    assert classify_status(503, {}, "", 60).kind == "server"


def test_json_answers_are_extracted_and_validated() -> None:
    schema = {
        "type": "object",
        "required": ["score"],
        "properties": {"score": {"type": "number", "minimum": 0, "maximum": 1}},
    }
    assert parse_json_answer('```json\n{"score": 0.5}\n```', schema) == ({"score": 0.5}, [])
    assert parse_json_answer('Sure! {"score": 0.7} hope it helps', schema)[1] == []
    value, errors = parse_json_answer('{"score": 3}', schema)
    assert value == {"score": 3}
    assert errors
    assert "score" in errors[0]
    assert parse_json_answer("no json here", schema)[1] == ["the answer is not a JSON object"]
    assert parse_json_answer("[1, 2]", None)[1]


def test_prompts_render_with_dates_in_both_calendars() -> None:
    moment = datetime(2026, 3, 21, 9, 0, tzinfo=UTC)
    system, user = render_prompt(
        "Answer in {{ language }}. Today is {{ today }} ({{ today_jalali }}).",
        "{{ input.title }} / {{ variables.title }}",
        {"title": "Barista"},
        "fa",
        now=moment,
    )
    assert system == "Answer in Persian. Today is 2026-03-21 (1405/01/01)."
    assert user == "Barista / Barista"
    with pytest.raises(Exception, match="does not fit"):
        render_prompt("x", "{{ input.missing }}", {}, "en")


def test_ai_settings_read_the_core_prefix_and_validate_routes() -> None:
    settings = Settings(
        secret_key=SecretStr("k" * 40),
        ai_routes={"fast": {"quality": 1, "latency": 2, "reference_seconds": 1}},
        _env_file=None,
    )
    assert set(settings.ai_routes) == {"fast"}
    with pytest.raises(ValidationError):
        Settings(secret_key=SecretStr("k" * 40), ai_routes={"fast": {"quality": 1}}, _env_file=None)


def test_prompt_names_in_dotted_and_path_form_are_the_same_prompt() -> None:
    assert prompt_path("fori.polish_text") == "prompts/fori/polish_text"
    assert prompt_path("prompts/fori/polish_text") == "prompts/fori/polish_text"
    assert prompt_path("kadr/screen.v2") == "kadr/screen.v2"
    assert prompt_path("plain") == "plain"
