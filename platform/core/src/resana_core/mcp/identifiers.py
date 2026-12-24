"""Core MCP identifier checks backported from resana_core.mcp.unsaid."""

import re
from typing import Any


def _parts(schema: dict[str, Any]) -> list[dict[str, Any]]:
    out = [schema]
    for part in (schema.get("anyOf") or []) + (schema.get("oneOf") or []):
        if isinstance(part, dict):
            out += _parts(part)
    return out


# what changes an address when an identifier becomes a part of it
_TURNS = re.compile(r"[/\\?#%\s\x00-\x1f\x7f]")


def _named_id(name: str) -> bool:
    return name in ("id", "ids") or name.endswith(("_id", "_ids"))


def strange(schema: dict[str, Any] | None, args: dict[str, Any], where: str = "") -> str:
    """Why an identifier in the call is none, before anyone is asked about it: ``x/../y`` could
    make the product reach another route than the one that was approved. A field is an identifier
    when the schema names it ``id`` or ``…_id``; a ``pattern`` of its own then decides. Text is
    never looked at, and the product still checks what it builds an address from."""
    for name, field in ((schema or {}).get("properties") or {}).items():
        value = args.get(name)
        if value is None or not isinstance(field, dict):
            continue
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                for part in _parts(field):
                    inner = part.get("items") if isinstance(value, list) else part
                    if isinstance(inner, dict) and (why := strange(inner, item, f"{where}{name}.")):
                        return why
            elif isinstance(item, str) and not _fits(name, item, field):
                return f"{where}{name}: this is not an identifier; use one a tool gave you"
    return ""


def _fits(name: str, value: str, field: dict[str, Any]) -> bool:
    if not _named_id(name):
        return True
    parts = _parts(field)
    parts += [p["items"] for p in parts if isinstance(p.get("items"), dict)]
    patterns = [p["pattern"] for p in parts if isinstance(p.get("pattern"), str)]
    if patterns:
        try:
            return "\n" not in value and any(re.search(p, value) for p in patterns)
        except re.error:  # written for another language's expressions: the product decides
            return True
    if any(p.get("enum") or p.get("format") for p in parts):
        return True
    return value not in ("", ".", "..") and not _TURNS.search(value)
