"""AI endpoints: prompts by id, chat (product shapes and OpenAI-compatible), embeddings, rerank,
transcription and evidence-based match scores. All model traffic goes through the router and the
AI gateway (budgets, PII masking, metering, breakers, tracing)."""

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.ai.catalog import ModelInfo
from resana_core.ai.gateway import problem_for
from resana_core.ai.router import AiRequestError, AiUnavailableError, ChatRequest, rerank_lexical
from resana_core.api.v1_services import _file_for
from resana_core.deps import Authed, Caller, Db, OrgHint, Rt, ServiceCaller, org_scope
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.providers.embeddings import cosine
from resana_core.runtime import Runtime
from resana_core.services import ai, files, matching

router = APIRouter(prefix="/platform/v1", tags=["ai"])

ROLES = frozenset({"system", "user", "assistant", "tool", "developer"})


class PromptIn(BaseModel):
    title: str
    system: str
    user: str
    output_schema: dict[str, Any]
    params: dict[str, Any] = Field(default_factory=dict)


class ChatIn(BaseModel):
    """Every product shape of ``/ai/chat/completions``.

    With ``prompt_id`` a registered prompt runs: ``input`` (Kadr) or ``variables`` (Ahanroba) fill
    its template and ``messages`` (Niroo) follow it. Without it the call is a raw chat over
    ``messages`` routed by ``route`` or ``model``, like the OpenAI-compatible endpoint.
    """

    model_config = ConfigDict(extra="allow")

    prompt_id: str | None = None
    input: dict[str, Any] | None = None
    variables: dict[str, Any] | None = None
    messages: list[dict[str, Any]] | None = None
    locale: str = "en"
    response_format: Any = None
    route: str | None = None
    model: str | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    max_completion_tokens: int | None = Field(default=None, ge=1, le=200_000)
    stream: bool = False
    org_id: str | None = None
    tenant: str | None = None
    run_id: str | None = None
    metadata: dict[str, Any] | None = None


class CompletionIn(BaseModel):
    """Fori: ``{"prompt": "fori.polish_text", "input": {...}}`` runs ``prompts/fori/polish_text``.

    ``output`` is the prompt's ``text`` (or ``output``) field when its schema has one, otherwise the
    whole structured output.
    """

    prompt: str
    input: dict[str, Any] = Field(default_factory=dict)
    locale: str = "fa"
    org_id: str | None = None


class EmbeddingsIn(BaseModel):
    input: list[str] | str
    model: str | None = None
    org_id: str | None = None


class RerankIn(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    documents: list[str] = Field(min_length=1, max_length=500)
    top_n: int | None = Field(default=None, ge=1, le=500)
    model: str | None = None
    org_id: str | None = None


class TranscribeIn(BaseModel):
    file_id: str
    language: str = "fa"
    prompt: str | None = None
    org_id: str | None = None
    features: list[str] = Field(default_factory=lambda: ["text"])


class MatchIn(BaseModel):
    """Kadr: ``criteria`` + ``text``; Niroo: ``criteria`` with evidence; Ahanroba: ``requirements``."""

    model_config = ConfigDict(extra="allow")

    criteria: list[dict[str, Any]] | None = None
    text: str | None = None
    requirements: dict[str, Any] | None = None
    candidate: dict[str, Any] | None = None
    org_id: str | None = None
    tenant: str | None = None


def product_of(who: Caller) -> str:
    return who.product or "core"


async def org_for(
    session: AsyncSession, who: Caller, header: str | None, *body: str | None
) -> str | None:
    """The org a call is for: ``X-Resana-Org`` or the body's ``org_id``/``tenant``."""
    org = header or next((value for value in body if value), None)
    if not org:
        return None
    return await org_scope(session, who, org)


async def _release(session: AsyncSession) -> None:
    """Close the request's transaction before a model call so no connection idles on it."""
    await session.commit()


# ---- prompts ---------------------------------------------------------------------------------


@router.put("/ai/prompts/{prompt_id:path}")
async def register_prompt(
    prompt_id: str, body: PromptIn, who: ServiceCaller, session: Db
) -> dict[str, Any]:
    version = await ai.register_prompt(
        session,
        product=product_of(who),
        prompt_id=prompt_path(prompt_id),
        spec=body.model_dump(),
        registered_by=who.client_id,
    )
    return {"prompt_id": version.prompt_id, "version": version.version, "digest": version.digest}


@router.get("/ai/prompts/{prompt_id:path}")
async def get_prompt(prompt_id: str, who: ServiceCaller, session: Db) -> dict[str, Any]:
    prompt_id = prompt_path(prompt_id)
    _own_prompt(who, prompt_id)
    version = await ai.active_prompt(session, prompt_id)
    return {
        "prompt_id": version.prompt_id,
        "version": version.version,
        "digest": version.digest,
        "title": version.title,
        "output_schema": version.output_schema,
        "params": version.params,
        "created_at": version.created_at.isoformat(),
    }


def _own_prompt(who: Caller, prompt_id: str) -> None:
    product = product_of(who)
    if not (prompt_id.startswith(f"prompts/{product}/") or prompt_id.startswith("prompts/core/")):
        raise not_found("prompt")  # another product's prompts are not there for this one


# ---- chat ------------------------------------------------------------------------------------


@router.post("/ai/chat/completions", response_model=None)
async def chat_completions(
    body: ChatIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any] | StreamingResponse | JSONResponse:
    org_id = await org_for(session, who, org, body.org_id, body.tenant)
    if body.prompt_id:
        prompt_id = prompt_path(body.prompt_id)
        _own_prompt(who, prompt_id)
        await _release(session)
        result = await ai.run_prompt(
            rt,
            prompt_id=prompt_id,
            payload=body.input or body.variables or {},
            product=product_of(who),
            org_id=org_id,
            locale=body.locale,
            messages=body.messages,
            run_id=body.run_id,
        )
        content = json.dumps(result["output"], ensure_ascii=False)
        return {
            **result,
            "object": "chat.completion",
            "id": result["call_id"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        }
    if not body.messages:
        raise invalid("either prompt_id or messages is required")
    await _release(session)
    return await _raw_chat(rt, who, body, org_id)


@router.post("/ai/openai/v1/chat/completions", response_model=None)
async def openai_chat(
    body: ChatIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any] | StreamingResponse | JSONResponse:
    """OpenAI Chat Completions, routed: ``model`` is a route (``fast``, ``smart`` …) or a model id.

    Point any OpenAI client at ``{CORE}/platform/v1/ai/openai/v1`` with a Core access token as the
    API key. ``X-Resana-Org`` (or ``metadata.org_id``) selects the org whose budget is charged.
    """
    if not body.messages:
        raise invalid("messages is required")
    meta_org = str((body.metadata or {}).get("org_id") or "") or None
    org_id = await org_for(session, who, org, body.org_id, meta_org)
    await _release(session)
    return await _raw_chat(rt, who, body, org_id)


@router.get("/ai/openai/v1/models")
async def openai_models(who: Authed, rt: Rt) -> dict[str, Any]:
    router_ = rt.llm
    data: list[dict[str, Any]] = [
        {"id": name, "object": "model", "owned_by": "resana", "created": 0, "route": True}
        for name in sorted(router_.route_specs)
    ]
    models = router_.catalog.chat() + [m for m in router_.static_models if m.kind == "chat"]
    data.extend(_model_entry(m) for m in models if router_.allowed(m)[0])
    return {"object": "list", "data": data}


def _model_entry(model: ModelInfo) -> dict[str, Any]:
    flags = (
        ("tools", model.tools),
        ("json_schema", model.json_schema),
        ("vision", model.vision),
        ("audio", model.audio),
        ("reasoning", model.reasoning),
    )
    return {
        "id": model.id,
        "object": "model",
        "owned_by": model.provider,
        "created": 0,
        "context_length": model.context_length,
        "capabilities": sorted(name for name, ok in flags if ok),
    }


def _chat_request(
    body: ChatIn, who: Caller, org_id: str | None, router_routes: set[str]
) -> ChatRequest:
    messages = []
    for message in body.messages or []:
        role = str(message.get("role") or "")
        if role not in ROLES:
            raise invalid(f"unknown message role {role!r}")
        messages.append({**message, "role": "system" if role == "developer" else role})
    fmt = body.response_format
    if isinstance(fmt, str):
        fmt = {"type": "json_object"} if fmt == "json" else None
    model = body.model or body.route
    route = model if model in router_routes else None
    return ChatRequest(
        messages=messages,
        route=route or (None if model else "smart"),
        model=None if route else model,
        tools=body.tools or None,
        tool_choice=body.tool_choice,
        response_format=fmt if isinstance(fmt, dict) else None,
        temperature=body.temperature,
        max_tokens=body.max_completion_tokens or body.max_tokens,
        product=product_of(who),
        org_id=org_id,
        run_id=body.run_id,
    )


async def _raw_chat(
    rt: Runtime, who: Caller, body: ChatIn, org_id: str | None
) -> dict[str, Any] | StreamingResponse | JSONResponse:
    request = _chat_request(body, who, org_id, set(rt.llm.route_specs))
    gateway = rt.ai.gateway
    if not body.stream:
        result, call_id = await gateway.chat(request)
        out = result.openai()
        out["resana"] = {
            "call_id": call_id,
            "route": result.route,
            "provider": result.provider,
            "cached": result.cached,
            "attempts": result.attempts,
            "cost_usd": round(result.usage.cost_usd, 8),
        }
        return out
    chunks = await gateway.stream(request)
    try:
        first = await anext(chunks)
    except StopAsyncIteration:
        first = None
    except (AiUnavailableError, AiRequestError) as exc:
        raise problem_for(exc) from exc
    return StreamingResponse(
        _sse(first, chunks),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _sse(
    first: dict[str, Any] | None, rest: AsyncIterator[dict[str, Any]]
) -> AsyncIterator[bytes]:
    if first is not None:
        yield f"data: {json.dumps(first, ensure_ascii=False)}\n\n".encode()
    try:
        async for chunk in rest:
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode()
    except (AiUnavailableError, AiRequestError) as exc:
        error = {"error": {"message": str(exc)[:300], "type": "ai_unavailable"}}
        yield f"data: {json.dumps(error)}\n\n".encode()
    yield b"data: [DONE]\n\n"


@router.post("/ai/completions")
async def completions(
    body: CompletionIn, who: ServiceCaller, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    """Fori's completion: run a registered prompt and return its text (or structured) output."""
    prompt_id = prompt_path(body.prompt)
    _own_prompt(who, prompt_id)
    org_id = await org_for(session, who, org, body.org_id)
    await _release(session)
    result = await ai.run_prompt(
        rt,
        prompt_id=prompt_id,
        payload=body.input,
        product=product_of(who),
        org_id=org_id,
        locale=body.locale,
    )
    output = result["output"]
    if isinstance(output, dict):
        text = output.get("text") if "text" in output else output.get("output")
        if isinstance(text, str):
            output = text
    return {**result, "output": output}


def prompt_path(name: str) -> str:
    """``fori.polish_text`` and ``prompts/fori/polish_text`` name the same prompt."""
    if name.startswith("prompts/") or "/" in name:
        return name
    product, _, rest = name.partition(".")
    return f"prompts/{product}/{rest}" if rest else name


# ---- embeddings, rerank, transcription ---------------------------------------------------------


@router.post("/ai/embeddings")
async def embeddings(
    body: EmbeddingsIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    texts = [body.input] if isinstance(body.input, str) else body.input
    if not texts or len(texts) > 256:
        raise invalid("input must hold 1 to 256 texts")
    org_id = await org_for(session, who, org, body.org_id)
    await _release(session)
    model, vectors, usage = await rt.ai.gateway.embed(
        texts, product=product_of(who), org_id=org_id, model=body.model
    )
    return {
        "object": "list",
        "model": model,
        "data": [
            {"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)
        ],
        "usage": {"prompt_tokens": usage.input_tokens, "total_tokens": usage.total},
    }


@router.post("/ai/rerank")
async def rerank(body: RerankIn, who: Authed, session: Db, rt: Rt, org: OrgHint) -> dict[str, Any]:
    """Order documents by relevance: embedding cosine when an embedding model answers, BM25
    otherwise (``method`` says which)."""
    org_id = await org_for(session, who, org, body.org_id)
    await _release(session)
    method = "bm25"
    model: str | None = None
    ranked: list[tuple[int, float]] = []
    if rt.llm.embeddings_configured:
        try:
            model, vectors, _ = await rt.ai.gateway.embed(
                [body.query, *body.documents],
                product=product_of(who),
                org_id=org_id,
                model=body.model,
            )
        except ProblemError as exc:
            if exc.status == 402:
                raise
            vectors = []
        if vectors:
            query, docs = vectors[0], vectors[1:]
            ranked = sorted(
                ((i, round(cosine(query, d), 4)) for i, d in enumerate(docs)),
                key=lambda item: -item[1],
            )
            method = "embedding"
    if not ranked:
        ranked = rerank_lexical(body.query, body.documents)
        model = None
    top = ranked[: body.top_n] if body.top_n else ranked
    return {
        "model": model,
        "method": method,
        "results": [
            {"index": i, "relevance_score": score, "document": {"text": body.documents[i]}}
            for i, score in top
        ],
    }


@router.post("/ai/audio/transcriptions")
async def transcriptions(
    request: Request, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    """Speech to text. Multipart (``file``, ``language``, ``prompt``; Niroo) or JSON with a Core
    ``file_id`` (Fori)."""
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            raise invalid("file is required")
        audio = await upload.read()
        filename = upload.filename or "audio"
        mime = upload.content_type
        language = str(form.get("language") or "fa")
        hint = str(form.get("prompt") or "") or None
        org_id = await org_for(session, who, org, str(form.get("org_id") or "") or None)
    else:
        body = TranscribeIn.model_validate(await request.json())
        stored = await _file_for(session, who, body.file_id, org)
        if stored.scan_status not in ("clean", "skipped"):
            raise ProblemError(409, "scan_pending", "the file is not available yet")
        audio = await files.read(rt, stored)
        filename, mime = stored.name, stored.content_type
        language, hint = body.language, body.prompt
        org_id = await org_for(session, who, org, body.org_id, stored.org_id)
    await _release(session)
    text, model = await rt.ai.gateway.transcribe(
        audio,
        filename=filename,
        content_type=mime,
        language=language,
        hint=hint,
        product=product_of(who),
        org_id=org_id,
    )
    return {"text": text, "language": language, "model": model}


# ---- matching --------------------------------------------------------------------------------


@router.post("/match/score")
async def match(body: MatchIn, who: Authed, session: Db, rt: Rt, org: OrgHint) -> dict[str, Any]:
    """Three shapes: Ahanroba's ``requirements`` + ``candidate`` (evidence per requirement and the
    unmet must-haves), Niroo's ``criteria`` of ``{criterion, weight, evidence}`` and Kadr's
    ``criteria`` of ``{criterion_id, text, weight}`` scored against the résumé ``text``."""
    org_id = await org_for(session, who, org, body.org_id, body.tenant)
    await _release(session)
    product = product_of(who)
    if body.requirements is not None or body.candidate is not None:
        return await matching.requirements(
            rt,
            wanted=body.requirements or {},
            candidate=body.candidate or {},
            product=product,
            org_id=org_id,
        )
    criteria = body.criteria or []
    if any("criterion" in c for c in criteria):
        return await matching.weighted(rt, criteria=criteria, product=product, org_id=org_id)
    if not body.text:
        raise invalid("send criteria with text, criteria with evidence, or requirements")
    return await ai.match_score(
        rt, criteria=criteria, text=body.text, product=product, org_id=org_id
    )
