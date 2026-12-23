from collections.abc import Iterable
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ProblemError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        detail: str | None = None,
        *,
        headers: dict[str, str] | None = None,
        **extra: Any,
    ) -> None:
        super().__init__(detail or code)
        self.status = status
        self.code = code
        self.detail = detail or code.replace("_", " ")
        self.headers = dict(headers or {})
        self.extra = extra

    def body(self) -> dict[str, Any]:
        return {
            "type": f"https://docs.resana.ai/problems/{self.code}",
            "title": self.code.replace("_", " ").capitalize(),
            "status": self.status,
            "detail": self.detail,
            "code": f"CORE_{self.code.upper()}",
            **self.extra,
        }


def not_found(what: str) -> ProblemError:
    return ProblemError(404, "not_found", f"{what} not found")


def forbidden(detail: str = "you are not allowed to do this") -> ProblemError:
    return ProblemError(403, "forbidden", detail)


def conflict(detail: str, **extra: Any) -> ProblemError:
    return ProblemError(409, "conflict", detail, **extra)


def invalid(detail: str, **extra: Any) -> ProblemError:
    return ProblemError(422, "validation_error", detail, **extra)


def insufficient_scope(needed: Iterable[str]) -> ProblemError:
    """403 for a token without a scope the call needs (RFC 6750 section 3.1)."""
    scope = " ".join(needed)
    return ProblemError(
        403,
        "insufficient_scope",
        f"this call needs a token with the scope {scope}",
        headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{scope}"'},
        scope=scope,
    )


async def problem_handler(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ProblemError):
        raise exc
    headers = dict(exc.headers)
    if "retry_after" in exc.extra:
        headers["Retry-After"] = str(exc.extra["retry_after"])
    return JSONResponse(
        exc.body(),
        status_code=exc.status,
        media_type="application/problem+json",
        headers=headers or None,
    )
