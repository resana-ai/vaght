"""structlog JSON logging for the API and workers. Never log personal data (handbook §6.11).

:func:`redact` is the safety net, not the policy: it masks sensitive keys and scrubs phone numbers,
emails, IBANs and national ids from string values before anything is rendered.
"""

import logging
import re
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog
from structlog.tracebacks import ExceptionDictTransformer

SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "password",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "phone",
        "mobile",
        "email",
        "national_id",
        "iban",
        "card_number",
        "address",
    }
)
MASK = "***"
_PATTERNS = (
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),  # email
    re.compile(r"(?<!\d)(?:\+?98|0098|0)?9\d{9}(?!\d)"),  # Iranian mobile
    re.compile(r"\bIR\d{24}\b", re.IGNORECASE),  # IBAN (Sheba)
    re.compile(r"(?<!\d)\d{10}(?!\d)"),  # national id
)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        for pattern in _PATTERNS:
            value = pattern.sub(MASK, value)
        return value
    if isinstance(value, Mapping):
        return {k: _mask(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(_scrub(v) for v in value)
    return value


def _mask(key: str, value: Any) -> Any:
    return MASK if key.lower() in SENSITIVE_KEYS else _scrub(value)


def redact(_: Any, __: str, event: MutableMapping[str, Any]) -> dict[str, Any]:
    """structlog processor: mask sensitive keys and personal data patterns in every field."""
    return {k: _mask(k, v) for k, v in event.items()}


def configure_logging(level: str = "INFO", extra_processors: list[Any] | None = None) -> None:
    """JSON lines on stdout for structlog *and* the standard library (uvicorn, alembic, …)."""
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        *(extra_processors or []),
    ]
    # never the local variables: they hold keys and people's texts
    tracebacks = structlog.processors.ExceptionRenderer(ExceptionDictTransformer(show_locals=False))
    renderer = structlog.processors.JSONRenderer(ensure_ascii=False)
    structlog.configure(
        processors=[*shared, tracebacks, redact, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[level.upper()]
        ),
        cache_logger_on_first_use=True,
    )
    handler = logging.StreamHandler()
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[*shared, structlog.stdlib.add_logger_name],
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                tracebacks,
                redact,
                renderer,
            ],
        )
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    access = logging.getLogger("uvicorn.access")  # requests are logged by the app, without probes
    access.handlers.clear()
    access.propagate = False
    # a line per outbound call is noise at INFO (callers log the failures); DEBUG keeps them
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(
            logging.WARNING if root.level > logging.DEBUG else logging.NOTSET
        )
