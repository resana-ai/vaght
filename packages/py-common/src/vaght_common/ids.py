"""Opaque, time-ordered ids with a type prefix (README §7): ``ref_01JA…``."""

import base64
import re
import uuid

_CROCKFORD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "0123456789ABCDEFGHJKMNPQRSTVWXYZ")
_ID = re.compile(r"^[a-z][a-z0-9]{1,15}_[0-9A-HJKMNP-TV-Z]{26}$")


def new_id(prefix: str) -> str:
    """Time-ordered, URL-safe id such as ``asm_01J9ZK3Q…``, sortable like a ULID (uuid7)."""
    raw = base64.b32encode(uuid.uuid7().bytes).decode().rstrip("=")
    return f"{prefix}_{raw.translate(_CROCKFORD)}"


def is_id(value: str, prefix: str | None = None) -> bool:
    """True when ``value`` looks like an id from :func:`new_id` (optionally with ``prefix``)."""
    if not _ID.match(value):
        return False
    return prefix is None or value.startswith(f"{prefix}_")
