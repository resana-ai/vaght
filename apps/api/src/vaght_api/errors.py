"""RFC 9457 problem details for every error (README §7): type URL, code, trace_id; fa/en titles."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from vaght_api.i18n import request_language, title_for

PROBLEM_BASE = "https://vaght.resana.ai/problems/"
PROBLEM_JSON = "application/problem+json"


class ValidationIssue(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ProblemDetail(BaseModel):
    """RFC 9457 problem as this API sends it (``application/problem+json``)."""

    model_config = ConfigDict(extra="allow")

    type: str = Field(examples=["https://vaght.resana.ai/problems/not-found"])
    title: str = Field(description="Localised from Accept-Language (fa or en)")
    status: int
    detail: str | None = None
    instance: str
    code: str = Field(description="Stable machine-readable code, never translated")
    trace_id: str = Field(description="Quote it when reporting a problem")
    errors: list[ValidationIssue] | None = Field(None, description="Only on validation errors")


_DESCRIPTIONS = {
    400: "Bad request",
    401: "Authentication required",
    402: "Beyond the organisation's plan (a limit or a feature it does not include)",
    403: "Missing scope or relation in the organisation (X-Resana-Org)",
    404: "Not found, or not visible to the caller",
    409: "Conflicts with the current state",
    410: "The link or hold has expired, or the opening has closed",
    412: "If-Match does not match the current ETag",
    422: "Invalid input, or an Idempotency-Key reused with a different body",
    428: "If-Match is required",
    429: "Too many requests (see Retry-After)",
}
STANDARD_ERRORS = (400, 401, 403, 404, 409, 422, 429)


def problem_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI ``responses=`` entries that document RFC 9457 problems for these status codes."""
    schema = {"$ref": "#/components/schemas/ProblemDetail"}
    return {
        status: {
            "model": ProblemDetail,
            "description": _DESCRIPTIONS.get(status, "Problem"),
            "content": {PROBLEM_JSON: {"schema": schema}},
        }
        for status in statuses
    }


class Problem(Exception):  # noqa: N818 — RFC 9457 name used across the codebase
    """Raise anywhere: ``raise Problem(409, "duplicate-referral", "Already referred")``."""

    def __init__(
        self, status: int, slug: str, title: str, detail: str | None = None, **extra: Any
    ) -> None:
        super().__init__(title)
        self.status, self.slug, self.title, self.detail, self.extra = (
            status,
            slug,
            title,
            detail,
            extra,
        )


def trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else ""


def problem_response(
    request: Request, status: int, slug: str, title: str, detail: str | None = None, **extra: Any
) -> JSONResponse:
    body = {
        "type": PROBLEM_BASE + slug,
        "title": title_for(slug, request_language(request), title),
        "status": status,
        "detail": detail,
        "instance": request.url.path,
        "code": slug.replace("-", "_"),
        "trace_id": trace_id(),
        **extra,
    }
    headers = {"Retry-After": str(extra["retry_after"])} if "retry_after" in extra else None
    return JSONResponse(
        jsonable_encoder(body), status_code=status, media_type=PROBLEM_JSON, headers=headers
    )


_STATUS_SLUGS = {
    400: ("bad-request", "Bad request"),
    401: ("unauthenticated", "Authentication required"),
    403: ("forbidden", "Not allowed"),
    404: ("not-found", "Not found"),
    405: ("method-not-allowed", "Method not allowed"),
    409: ("conflict", "Conflict with the current state"),
    429: ("rate-limited", "Too many requests"),
}


_METHODS = frozenset({"get", "put", "post", "delete", "patch"})


def problem_only_openapi(app: FastAPI) -> None:
    """Document error responses as ``application/problem+json`` only (FastAPI also adds JSON)."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = generate()
        for path, operations in schema.get("paths", {}).items():
            for method, operation in operations.items():
                if method not in _METHODS or not path.startswith("/v1/"):
                    continue
                responses = operation.setdefault("responses", {})
                # a body that is not JSON at all is a 400, any route may be rate limited
                wanted = (429,) if "requestBody" not in operation else (400, 429)
                for status, entry in problem_responses(*wanted).items():
                    if str(status) not in responses:
                        responses[str(status)] = {k: v for k, v in entry.items() if k != "model"}
        for operations in schema.get("paths", {}).values():
            for operation in operations.values():
                if not isinstance(operation, dict):
                    continue
                for status, response in operation.get("responses", {}).items():
                    content = response.setdefault("content", {})
                    if status.isdigit() and int(status) >= 400:
                        # every error is a problem, however the route declared (or defaulted) it
                        content.clear()
                        content[PROBLEM_JSON] = {
                            "schema": {"$ref": "#/components/schemas/ProblemDetail"}
                        }
                    elif PROBLEM_JSON in content:
                        content.pop("application/json", None)
        return schema

    app.openapi = openapi  # type: ignore[method-assign]


def install_problem_handlers(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def problem_handler(request: Request, exc: Problem) -> JSONResponse:
        return problem_response(request, exc.status, exc.slug, exc.title, exc.detail, **exc.extra)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{k: v for k, v in e.items() if k in {"loc", "msg", "type"}} for e in exc.errors()]
        return problem_response(
            request, 422, "validation-error", "Invalid input", None, errors=errors
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        slug, title = _STATUS_SLUGS.get(exc.status_code, ("error", "Error"))
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail != title else None
        return problem_response(request, exc.status_code, slug, title, detail)
