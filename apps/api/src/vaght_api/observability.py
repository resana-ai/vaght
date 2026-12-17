"""OpenTelemetry traces, JSON logs with trace ids, and Prometheus RED metrics (handbook §16).

Metric names follow the OpenTelemetry HTTP semantic conventions so the SLO queries in Sloth and the
Argo Rollouts analysis (``http_server_request_duration_seconds_count{service=…}``) work unchanged.
"""

import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.routing import APIRoute, iter_route_contexts
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import BaseHTTPMiddleware

from vaght_api.db import SessionMaker, system_session
from vaght_api.models.platform import OutboxEvent
from vaght_common.logs import configure_logging

REQUEST_DURATION = Histogram(
    "http_server_request_duration_seconds",
    "Duration of HTTP server requests",
    ["service", "http_request_method", "http_route", "http_response_status_code"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 10),
)
EVENTS_PUBLISHED = Counter(
    "vaght_events_published_total", "CloudEvents relayed from the outbox", ["topic"]
)

AUDIT_REFUSED = Gauge(
    "vaght_audit_entries_refused",
    "Audit entries Core refused for good, by kind (deletion = about erased data); alert above 0",
    ["kind"],
)
OUTBOX_AGE = Gauge(
    "vaght_outbox_oldest_waiting_seconds", "Age of the oldest event or audit entry still waiting"
)


async def outbox_state(sessionmaker: SessionMaker) -> None:
    """The relay is a process of its own without an address, so the API reads its state here."""
    async with system_session(sessionmaker) as session:
        kinds = await session.execute(
            select(OutboxEvent.refused, func.count())
            .where(OutboxEvent.refused.is_not(None))
            .group_by(OutboxEvent.refused)
        )
        found = {str(kind): int(number) for kind, number in kinds}
        oldest = await session.scalar(
            select(func.min(OutboxEvent.created_at)).where(OutboxEvent.published_at.is_(None))
        )
    for kind in ("deletion", "entry"):
        AUDIT_REFUSED.labels(kind).set(found.get(kind, 0))
    OUTBOX_AGE.set((datetime.now(UTC) - oldest).total_seconds() if oldest else 0)


_access_log = structlog.get_logger("access")


def _trace_ids(_: Any, __: str, event: dict[str, Any]) -> dict[str, Any]:
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event["trace_id"] = format(ctx.trace_id, "032x")
        event["span_id"] = format(ctx.span_id, "016x")
    return event


class RouteTemplates:
    """Maps a request path to its OpenAPI template (``/v1/things/{thing_id}``) for metric labels.

    FastAPI 0.159 resolves included routers lazily, so the matched route only knows its own relative
    path; matching against the published templates keeps label cardinality bounded and stable.
    """

    def __init__(self, app: Any) -> None:
        self._app = app
        self._compiled: list[tuple[re.Pattern[str], str]] | None = None

    def _compile(self) -> list[tuple[re.Pattern[str], str]]:
        # Use the same resolved routes as FastAPI's OpenAPI exporter. Building the full
        # response schema here blocks the first request and retains it for every worker.
        routes = [
            (route.path_regex, route.path_format)
            for route in iter_route_contexts(self._app.routes)
            if isinstance(route.original_route, APIRoute)
            and route.include_in_schema
            and route.path_format
        ]
        # Literal segments win over parameters: /things/export before /things/{thing_id}.
        routes.sort(key=lambda pair: (pair[1].count("{"), -len(pair[1])))
        return routes

    def match(self, path: str) -> str:
        if self._compiled is None:
            self._compiled = self._compile()
        for pattern, template in self._compiled:
            if pattern.match(path) or (path.endswith("/") and pattern.match(path[:-1])):
                return template
        return "/mcp" if path.startswith("/mcp") else "unmatched"


class MetricsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, service: str, templates: RouteTemplates) -> None:
        super().__init__(app)
        self.service = service
        self.templates = templates

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            path = request.scope["path"]
            root_path = request.scope.get("root_path", "")
            if root_path and path.startswith(root_path):
                path = path[len(root_path) :]
            if path not in {"/livez", "/readyz", "/metrics"}:
                route = self.templates.match(path)
                elapsed = time.perf_counter() - start
                REQUEST_DURATION.labels(
                    self.service, request.method, route, str(status_code)
                ).observe(elapsed)
                _access_log.info(
                    "http_request",
                    method=request.method,
                    route=route,
                    status=status_code,
                    duration_ms=round(elapsed * 1000, 1),
                )


def setup_telemetry(
    app: FastAPI, service_name: str, endpoint: str | None, log_level: str = "INFO"
) -> None:
    configure_logging(log_level, extra_processors=[_trace_ids])
    app.add_middleware(MetricsMiddleware, service=service_name, templates=RouteTemplates(app))

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        try:
            await outbox_state(app.state.sessionmaker)
        except SQLAlchemyError, OSError:  # the other numbers still answer without the database
            structlog.get_logger().warning("outbox_state_unknown")
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    if not endpoint:
        return
    _instrument(app, service_name, endpoint)


def _instrument(
    app: FastAPI, service_name: str, endpoint: str
) -> None:  # pragma: no cover - OTLP glue
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name, "service.namespace": "resana"})
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    )
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="livez,readyz,metrics")
    SQLAlchemyInstrumentor().instrument()  # type: ignore[no-untyped-call]
    HTTPXClientInstrumentor().instrument()  # type: ignore[no-untyped-call]
