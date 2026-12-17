"""Allowlisted video locations for a booking. Never infer the Jitsi origin from a request."""

import re
import secrets
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from vaght_api.errors import Problem

LOCATION_KINDS = (
    "in_person",
    "phone",
    "meet",
    "teams",
    "custom",
    "sohbat",
    "jitsi",
    "zoom",
    "zoom_managed",
)
PRIVATE_LOCATIONS = frozenset({"meet", "teams", "zoom", "zoom_managed", "jitsi", "sohbat"})
HOST_LINKS = frozenset({"teams", "zoom"})

# Explicit HTTPS authority. Disallow credentials, ports, encoded authority, and URL controls.
_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.I)


def _safe_host(url: str) -> bool:
    if (
        not url.startswith("https://")
        or not url.isascii()
        or any(ord(c) <= 32 or ord(c) == 127 or c in r"\#" for c in url)
    ):
        return False
    try:
        parsed = urlsplit(url)
        return bool(parsed.netloc and _HOST.fullmatch(parsed.netloc))
    except ValueError:
        return False


def trusted_jitsi_base(value: str) -> str:
    """Allow e.g. https://meet.example.org/company. Empty disables the provider."""
    if value == "":
        return ""
    if (
        not _safe_host(value)
        or "?" in value
        or len(value) > 350
        or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", urlsplit(value).path)
    ):
        raise ValueError("VAGHT_JITSI_BASE_URL must be an HTTPS origin, optionally with a path")
    return value.rstrip("/")


def new_jitsi_room(base: str) -> str:
    if not base:
        raise Problem(409, "jitsi-unavailable", "The Jitsi service is disabled")
    # A fresh capability for each confirmation or reschedule, independent of public identifiers.
    return f"{trusted_jitsi_base(base)}/vaght-{secrets.token_hex(24)}"


def _valid_link(kind: str, url: str) -> bool:
    if not _safe_host(url) or len(url) > 500:
        return False
    parsed = urlsplit(url)
    host = parsed.netloc.lower()
    try:
        params = parse_qsl(
            parsed.query, strict_parsing=True, max_num_fields=3, keep_blank_values=True
        )
    except ValueError:
        return False
    if len(params) != len(dict(params)) or any(
        not value or any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in value)
        for _, value in params
    ):
        return False
    if kind == "zoom":
        return (
            (host == "zoom.us" or host.endswith(".zoom.us"))
            and bool(re.fullmatch(r"/j/[0-9]{9,11}/?", parsed.path))
            and all(k == "pwd" and re.fullmatch(r"[A-Za-z0-9._~-]{1,160}", v) for k, v in params)
        )
    if kind == "teams":
        if host not in {"teams.live.com", "teams.microsoft.com"}:
            return False
        if re.fullmatch(r"/meet/[0-9]{7,20}/?", parsed.path):
            return all(k == "p" and re.fullmatch(r"[A-Za-z0-9._~-]{1,160}", v) for k, v in params)
        return bool(
            host == "teams.microsoft.com"
            and re.fullmatch(
                r"/l/meetup-join/19:meeting_[A-Za-z0-9._=-]+@thread\.v2/0/?", unquote(parsed.path)
            )
            and all(k in {"context", "anon"} for k, _ in params)
        )
    return False


def checked_link(kind: str, url: Any) -> str:
    if not isinstance(url, str) or not _valid_link(kind, url):
        raise Problem(422, "invalid-meeting-link", "Use the provider's HTTPS meeting link")
    return url


def visible_detail(kind: str, status: str, detail: dict[str, Any] | None) -> dict[str, Any]:
    """Only a confirmed booking carries a reusable conference capability."""
    if kind in PRIVATE_LOCATIONS and status != "confirmed":
        return {}
    if status in {"pending_approval", "pending_payment"}:  # a request does not open the door
        return {k: v for k, v in (detail or {}).items() if k in {"label", "phone_by"}}
    return detail or {}
