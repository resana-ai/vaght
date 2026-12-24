"""The AI endpoints on the running Core: free models over OpenRouter, budgets, metering, call logs.

Tests marked ``llm`` call real free models and are skipped when no OpenRouter key is in the
environment (``OPENROUTER_API_KEY``). Each one makes one model call unless a model fails over.
"""

import json
import os

import pytest
from harness import Core, new_org, sign_up
from sqlalchemy import select

from resana_core.models import AiCall
from resana_core.services import billing

pytestmark = pytest.mark.integration

needs_key = pytest.mark.skipif(
    not os.environ.get("OPENROUTER_API_KEY"), reason="no OpenRouter key in the environment"
)


async def test_models_list_routes_and_only_free_models(core: Core) -> None:
    person = await sign_up(core, "Model Reader")
    response = await core.http.get("/platform/v1/ai/openai/v1/models", headers=person.auth())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    routes = {m["id"] for m in data if m.get("route")}
    assert {"fast", "smart", "reasoning", "vision", "long_context"} <= routes
    models = [m for m in data if not m.get("route")]
    assert models, "the seed catalog has free chat models"
    assert all(m["id"].endswith(":free") for m in models)  # CORE_AI_FREE_MODELS_ONLY defaults on


async def test_products_register_prompts_under_their_own_name(core: Core) -> None:
    moaref = await core.service_token("moaref-api")
    spec = {
        "title": "Polish an ad",
        "system": "You edit job ads.",
        "user": "Polish: {{ input.text }}",
        "output_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        "params": {"route": "fast"},
    }
    auth = {"Authorization": f"Bearer {moaref}"}
    first = await core.http.put(
        "/platform/v1/ai/prompts/moaref.polish_probe", json=spec, headers=auth
    )
    assert first.status_code == 200, first.text
    assert first.json()["prompt_id"] == "prompts/moaref/polish_probe"
    again = await core.http.put(
        "/platform/v1/ai/prompts/prompts/moaref/polish_probe", json=spec, headers=auth
    )
    assert again.json()["version"] == first.json()["version"]  # same digest, same version

    other = {"Authorization": f"Bearer {await core.service_token('testprod-api')}"}
    foreign = await core.http.get("/platform/v1/ai/prompts/moaref.polish_probe", headers=other)
    assert foreign.status_code == 404  # another product's prompt is not there for it
    squat = await core.http.put("/platform/v1/ai/prompts/moaref.other", json=spec, headers=other)
    assert squat.status_code == 403
    assert squat.json()["code"] == "CORE_FORBIDDEN", squat.text


async def test_chat_needs_messages_or_a_prompt(core: Core) -> None:
    person = await sign_up(core, "Empty Asker")
    response = await core.http.post(
        "/platform/v1/ai/openai/v1/chat/completions",
        json={"model": "fast", "messages": []},
        headers=person.auth(),
    )
    assert response.status_code == 422
    unknown = await core.http.post(
        "/platform/v1/ai/openai/v1/chat/completions",
        json={"model": "fast", "messages": [{"role": "robot", "content": "hi"}]},
        headers=person.auth(),
    )
    assert unknown.status_code == 422


@pytest.mark.llm
@needs_key
async def test_openai_endpoint_answers_logs_and_meters(core: Core) -> None:
    person = await sign_up(core, "Fast Asker")
    org = await new_org(core, person, "Fast Asker Co")
    response = await core.http.post(
        "/platform/v1/ai/openai/v1/chat/completions",
        json={
            "model": "fast",
            "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
            "max_tokens": 400,
        },
        headers=person.auth(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["model"].endswith(":free")
    assert body["choices"][0]["message"]["content"].strip()
    assert body["resana"]["route"] == "fast"
    assert body["usage"]["total_tokens"] > 0

    async with core.rt.sessionmaker() as session:
        call = await session.scalar(select(AiCall).where(AiCall.id == body["resana"]["call_id"]))
        assert call is not None
        # the product is the caller's client (Kadr's web app signed this person in)
        assert (call.status, call.route, call.org_id, call.product) == ("ok", "fast", org, "kadr")
        used = await billing.usage(session, org, "kadr")
    assert used.get("ai_requests") == 1
    assert used.get("ai_tokens") == body["usage"]["total_tokens"]


@pytest.mark.llm
@needs_key
async def test_openai_endpoint_streams_server_sent_events(core: Core) -> None:
    person = await sign_up(core, "Stream Reader")
    await new_org(core, person, "Stream Reader Co")
    chunks: list[dict[str, object]] = []
    async with core.http.stream(
        "POST",
        "/platform/v1/ai/openai/v1/chat/completions",
        json={
            "model": "fast",
            "stream": True,
            "messages": [{"role": "user", "content": "Count from 1 to 5, separated by spaces."}],
            "max_tokens": 400,
        },
        headers=person.auth(),
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        done = False
        async for line in response.aiter_lines():
            if not line.startswith("data: "):
                continue
            if line == "data: [DONE]":
                done = True
                break
            chunks.append(json.loads(line[6:]))
    assert done
    assert not any("error" in chunk for chunk in chunks), chunks[-1:]
    text = "".join(
        str((c["choices"][0].get("delta") or {}).get("content") or "")  # type: ignore[index]
        for c in chunks
        if c.get("choices")
    )
    assert "3" in text


@pytest.mark.llm
@needs_key
async def test_a_completion_returns_the_text_of_a_structured_prompt(core: Core) -> None:
    moaref = {"Authorization": f"Bearer {await core.service_token('moaref-api')}"}
    spec = {
        "title": "Polish text",
        "system": "You fix spelling and spacing in Persian text. Keep the meaning.",
        "user": 'Fix this text and answer as JSON {"text": "..."}:\n{{ input.text }}',
        "output_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
        "params": {"route": "fast", "temperature": 0},
    }
    registered = await core.http.put(
        "/platform/v1/ai/prompts/moaref.polish_text", json=spec, headers=moaref
    )
    assert registered.status_code == 200, registered.text
    response = await core.http.post(
        "/platform/v1/ai/completions",
        json={"prompt": "moaref.polish_text", "input": {"text": "ما به یک برنامه نویس نیاز داریم"}},
        headers=moaref,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body["output"], str)
    assert "برنامه" in body["output"]
    assert body["prompt_version"] == f"prompts/moaref/polish_text@{registered.json()['version']}"
