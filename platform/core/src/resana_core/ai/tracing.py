"""OpenTelemetry spans for model calls, agent runs, their turns and tool calls.

Attributes follow the OpenTelemetry GenAI semantic conventions (``gen_ai.*``) so any OTLP backend
(Langfuse, Tempo, Jaeger, Honeycomb) groups them as LLM generations, agent invocations and tool
executions. Prompts and outputs are attached only when ``CORE_AI_TRACE_CONTENT=true`` and are
always the PII-masked text that was (or would have been) sent to an external model.

An agent run is one trace, however long it waits and however many workers drive it. The run gets a
trace id when it is created (``agent_runs.trace_id``). Every worker turn is an ``agent_turn`` span
whose parent is the run's root span, and the model and tool calls of the turn are its children.
The root span, ``invoke_agent <agent>``, is exported once, when the run ends, with the run's start
and end times. Its span id follows from the run id, so the turns can name it as their parent long
before it exists.
"""

import hashlib
import json
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    SpanKind,
    Status,
    StatusCode,
    TraceFlags,
)

tracer = trace.get_tracer("resana_core.ai", "2.0.0")

_configured = {"done": False}
# the ids the next span gets, while a run's root span is being made
_pinned: ContextVar[tuple[int, int] | None] = ContextVar("resana_pinned_span_ids", default=None)
# the run a worker turn is on, and the root span waiting for that turn to end
_turn: ContextVar[tuple[str, list[Callable[[], None]]] | None] = ContextVar(
    "resana_agent_turn", default=None
)


class RunIds(RandomIdGenerator):
    """Random ids, except for a run's root span, whose ids follow from the run."""

    def generate_trace_id(self) -> int:
        pinned = _pinned.get()
        return pinned[0] if pinned else super().generate_trace_id()

    def generate_span_id(self) -> int:
        pinned = _pinned.get()
        return pinned[1] if pinned else super().generate_span_id()


def configure(service: str, endpoint: str | None) -> None:
    """Install the OTLP exporter once per process (no-op without an endpoint)."""
    if _configured["done"] or not endpoint:
        return
    from resana_core.kit.telemetry import setup_tracing

    setup_tracing(service, endpoint)
    provider = trace.get_tracer_provider()
    if isinstance(provider, TracerProvider):
        provider.id_generator = RunIds()  # tracers made from now on use it
    _configured["done"] = True


def new_trace_id() -> str:
    return secrets.token_hex(16)


def run_ids(run_id: str, trace_hex: str | None) -> tuple[int, int]:
    """The run's trace id and its root span's id."""
    trace_id = int(trace_hex, 16) if trace_hex else 0
    if not trace_id:  # a run created before runs had trace ids
        trace_id = int(hashlib.sha256(run_id.encode()).hexdigest()[:32], 16) or 1
    return trace_id, int(hashlib.sha256(f"root:{run_id}".encode()).hexdigest()[:16], 16) or 1


def _ns(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000_000)


def _clean(attributes: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in attributes.items():
        if value is None:
            continue
        if isinstance(value, (str, bool, int, float)):
            out[key] = value
        elif isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
            out[key] = list(value)
        else:
            out[key] = json.dumps(value, ensure_ascii=False, default=str)[:16_000]
    return out


def content(value: Any, enabled: bool) -> str | None:
    if not enabled or value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)[:32_000]


def _model_attributes(
    operation: str,
    *,
    model: str,
    provider: str,
    route: str | None,
    product: str,
    org_id: str | None,
    prompt_id: str | None,
    run_id: str | None,
    temperature: float | None,
    max_tokens: int | None,
    stream: bool,
) -> dict[str, Any]:
    return _clean(
        {
            "gen_ai.operation.name": operation,
            "gen_ai.system": provider,
            "gen_ai.provider.name": provider,
            "gen_ai.request.model": model,
            "gen_ai.request.temperature": temperature,
            "gen_ai.request.max_tokens": max_tokens,
            "gen_ai.request.stream": stream,
            "gen_ai.conversation.id": run_id,
            "resana.route": route,
            "resana.product": product,
            "resana.org_id": org_id,
            "resana.prompt_id": prompt_id,
        }
    )


def start_model_span(
    operation: str,
    *,
    model: str,
    provider: str,
    route: str | None,
    product: str,
    org_id: str | None,
    prompt_id: str | None = None,
    run_id: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    stream: bool = False,
) -> Span:
    """A span that is not made current: for streams, whose body runs across many awaits."""
    return tracer.start_span(
        f"{operation} {model}",
        kind=SpanKind.CLIENT,
        attributes=_model_attributes(
            operation,
            model=model,
            provider=provider,
            route=route,
            product=product,
            org_id=org_id,
            prompt_id=prompt_id,
            run_id=run_id,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=stream,
        ),
    )


@contextmanager
def model_span(
    operation: str,
    *,
    model: str,
    provider: str,
    route: str | None,
    product: str,
    org_id: str | None,
    prompt_id: str | None = None,
    run_id: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    stream: bool = False,
) -> Iterator[Span]:
    with tracer.start_as_current_span(
        f"{operation} {model}",
        kind=SpanKind.CLIENT,
        attributes=_model_attributes(
            operation,
            model=model,
            provider=provider,
            route=route,
            product=product,
            org_id=org_id,
            prompt_id=prompt_id,
            run_id=run_id,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=stream,
        ),
    ) as span:
        yield span


def record_response(
    span: Span,
    *,
    model: str | None,
    response_id: str | None,
    finish_reason: str | None,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float | None = None,
    cached: bool = False,
    input_messages: str | None = None,
    output_messages: str | None = None,
) -> None:
    span.set_attributes(
        _clean(
            {
                "gen_ai.response.model": model,
                "gen_ai.response.id": response_id,
                "gen_ai.response.finish_reasons": [finish_reason] if finish_reason else None,
                "gen_ai.usage.input_tokens": input_tokens,
                "gen_ai.usage.output_tokens": output_tokens,
                "resana.cost_usd": cost_usd,
                "resana.cached": cached,
                "gen_ai.input.messages": input_messages,
                "gen_ai.output.messages": output_messages,
            }
        )
    )


def fail(span: Span, error: BaseException | str, error_type: str) -> None:
    span.set_attribute("error.type", error_type)
    span.set_status(Status(StatusCode.ERROR, str(error)[:300]))


def _agent_attributes(
    *, agent: str, run_id: str, org_id: str, product: str, on_behalf_of: str | None
) -> dict[str, Any]:
    return _clean(
        {
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": agent,
            "gen_ai.agent.id": agent,
            "gen_ai.conversation.id": run_id,
            "resana.org_id": org_id,
            "resana.product": product,
            "user.id": on_behalf_of,
        }
    )


@contextmanager
def turn_span(
    *,
    run_id: str,
    trace_hex: str | None,
    agent: str,
    org_id: str,
    product: str,
    on_behalf_of: str | None,
    worker: str,
    attempt: int,
) -> Iterator[Span]:
    """One turn of a worker on a run, a child of the run's root span.

    A run that ends in this turn exports its root span once the turn has ended and committed, so the
    root covers the turn; a turn that fails leaves the run as it was and exports nothing.
    """
    trace_id, root = run_ids(run_id, trace_hex)
    parent = SpanContext(trace_id, root, is_remote=True, trace_flags=TraceFlags(TraceFlags.SAMPLED))
    attributes = _agent_attributes(
        agent=agent, run_id=run_id, org_id=org_id, product=product, on_behalf_of=on_behalf_of
    )
    attributes.update({"resana.worker": worker, "resana.attempt": attempt})
    with tracer.start_as_current_span(
        f"agent_turn {agent}",
        context=trace.set_span_in_context(NonRecordingSpan(parent)),
        kind=SpanKind.INTERNAL,
        attributes=attributes,
    ) as span:
        pending: list[Callable[[], None]] = []
        token = _turn.set((run_id, pending))
        try:
            yield span
        finally:
            _turn.reset(token)
    for export in pending:  # only reached when the turn did not raise
        export()


def end_run(
    *,
    run_id: str,
    trace_hex: str | None,
    agent: str,
    org_id: str,
    product: str,
    on_behalf_of: str | None,
    status: str,
    reason: str | None,
    started: datetime,
    ended: datetime,
    usage: dict[str, Any],
) -> None:
    """Export the run's root span, from its creation to its end (or to the end of this turn)."""
    attributes = _agent_attributes(
        agent=agent, run_id=run_id, org_id=org_id, product=product, on_behalf_of=on_behalf_of
    )
    attributes.update(
        _clean(
            {
                "resana.run_status": status,
                "resana.run_reason": reason,
                "gen_ai.usage.input_tokens": usage.get("input_tokens"),
                "gen_ai.usage.output_tokens": usage.get("output_tokens"),
                "resana.cost_usd": usage.get("cost_usd"),
                "resana.tool_calls": usage.get("tool_calls"),
                "resana.model_calls": usage.get("model_calls"),
            }
        )
    )

    def export() -> None:
        token = _pinned.set(run_ids(run_id, trace_hex))
        try:
            span = tracer.start_span(
                f"invoke_agent {agent}",
                context=Context(),
                kind=SpanKind.INTERNAL,
                attributes=attributes,
                start_time=_ns(started),
            )
        finally:
            _pinned.reset(token)
        if status in ("failed", "budget_exhausted"):
            span.set_status(Status(StatusCode.ERROR, (reason or status)[:300]))
        span.end(end_time=max(_ns(ended), _ns(started), time.time_ns()))

    turn = _turn.get()
    if turn and turn[0] == run_id:
        turn[1].append(export)
    else:
        export()


@contextmanager
def tool_span(*, tool: str, call_id: str | None, run_id: str | None) -> Iterator[Span]:
    """A tool call through the MCP gateway; the caller adds its class and outcome."""
    product = tool.split(".", 1)[0] if "." in tool else None
    with tracer.start_as_current_span(
        f"execute_tool {tool}",
        kind=SpanKind.CLIENT if product and product != "core" else SpanKind.INTERNAL,
        attributes=_clean(
            {
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": tool,
                "gen_ai.tool.call.id": call_id,
                "gen_ai.tool.type": "function",
                "gen_ai.conversation.id": run_id,
                "resana.product": product,
            }
        ),
    ) as span:
        yield span


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None
