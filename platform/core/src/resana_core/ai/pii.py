"""Reversible masking of personal data before text leaves for an external model.

Iranian identifiers are validated, not just pattern matched: a national code must pass its checksum,
a card number the Luhn check and a SHEBA/IBAN the ISO 13616 mod-97 check, so ordinary numbers in a
résumé (years, salaries, phone-like ids) are left alone. Matches become ``[[KIND_N]]`` placeholders
that are restored in the model's answer, in tool-call arguments and in streamed chunks.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from resana_core.kit.text import to_ascii_digits

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IBAN = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2}\d{2}(?:[ -]?[A-Za-z0-9]{4}){3,7}(?:[ -]?[A-Za-z0-9]{1,4})?)(?![A-Za-z0-9])"
)
_CARD = re.compile(r"(?<!\d)(\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}(?:[ -]?\d{3})?)(?!\d)")
_MOBILE = re.compile(r"(?<![\d+])((?:\+98|0098|0)?[ -]?9\d{2}[ -]?\d{3}[ -]?\d{4})(?!\d)")
# Iranian landlines: 0 + two-digit area code + eight digits (11 digits), so a 10-digit national
# code is never read as a phone number.
_LANDLINE = re.compile(r"(?<![\d+])((?:\+98[ -]?|0098[ -]?|0)[1-8]\d[ -]?\d{4}[ -]?\d{4})(?!\d)")
_NATIONAL = re.compile(r"(?<!\d)(\d{3}-?\d{6}-?\d)(?!\d)")
_PLACEHOLDER = re.compile(r"\[\[\s*([A-Z_]+_\d+)\s*\]\]")
_LOOSE = re.compile(r"\[?\[\s*([A-Z_]+_\d+)\s*\]\]?")

KINDS = ("EMAIL", "IBAN", "CARD", "PHONE", "NATIONAL_ID")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def valid_national_code(value: str) -> bool:
    digits = _digits(value)
    if len(digits) != 10 or len(set(digits)) == 1:
        return False
    check = int(digits[9])
    total = sum(int(digits[i]) * (10 - i) for i in range(9)) % 11
    return check == total if total < 2 else check == 11 - total


def luhn_ok(value: str) -> bool:
    digits = _digits(value)
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def iban_ok(value: str) -> bool:
    compact = re.sub(r"[ -]", "", value).upper()
    if not 15 <= len(compact) <= 34 or not compact[:2].isalpha():
        return False
    if compact.startswith("IR") and len(compact) != 26:
        return False
    rearranged = compact[4:] + compact[:4]
    numeric = "".join(str(int(c, 36)) for c in rearranged)
    return int(numeric) % 97 == 1


def _phone_ok(value: str) -> bool:
    digits = _digits(value)
    return 10 <= len(digits) <= 13


@dataclass(slots=True)
class _Match:
    start: int
    end: int
    kind: str
    priority: int


def find_pii(text: str) -> list[tuple[int, int, str]]:
    """Spans of personal data in ``text`` as (start, end, kind), non-overlapping and ordered."""
    normalized = to_ascii_digits(text)
    found = [_Match(m.start(), m.end(), "EMAIL", 0) for m in _EMAIL.finditer(normalized)]
    found += [
        _Match(m.start(1), m.end(1), "IBAN", 1)
        for m in _IBAN.finditer(normalized)
        if iban_ok(m.group(1))
    ]
    found += [
        _Match(m.start(1), m.end(1), "CARD", 2)
        for m in _CARD.finditer(normalized)
        if luhn_ok(m.group(1))
    ]
    for pattern in (_MOBILE, _LANDLINE):
        for match in pattern.finditer(normalized):
            if not _phone_ok(match.group(1)):
                continue
            start = match.start(1)
            while start < match.end(1) and normalized[start] in " -":
                start += 1
            found.append(_Match(start, match.end(1), "PHONE", 3))
    found += [
        _Match(m.start(1), m.end(1), "NATIONAL_ID", 4)
        for m in _NATIONAL.finditer(normalized)
        if valid_national_code(m.group(1))
    ]
    found.sort(key=lambda m: (m.priority, m.start))
    taken: list[_Match] = []
    for candidate in found:
        if all(candidate.end <= t.start or candidate.start >= t.end for t in taken):
            taken.append(candidate)
    return [(m.start, m.end, m.kind) for m in sorted(taken, key=lambda m: m.start)]


@dataclass(slots=True)
class Masker:
    """Holds the placeholder ↔ value mapping of one conversation (a call or an agent run)."""

    mapping: dict[str, str] = field(default_factory=dict)
    enabled: bool = True

    @classmethod
    def new(cls) -> Masker:
        return cls({})

    @classmethod
    def disabled(cls) -> Masker:
        return cls({}, enabled=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Masker:
        return cls(
            dict((data or {}).get("mapping") or {}), enabled=bool((data or {}).get("enabled", True))
        )

    def to_dict(self) -> dict[str, Any]:
        return {"mapping": dict(self.mapping), "enabled": self.enabled}

    @property
    def count(self) -> int:
        return len(self.mapping)

    def _token_for(self, kind: str, value: str) -> str:
        canonical = to_ascii_digits(value)
        for token, original in self.mapping.items():
            if to_ascii_digits(original) == canonical and token.startswith(f"[[{kind}_"):
                return token
        number = 1 + sum(1 for t in self.mapping if t.startswith(f"[[{kind}_"))
        token = f"[[{kind}_{number}]]"
        self.mapping[token] = value
        return token

    def mask(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        spans = find_pii(text)
        if not spans:
            return text
        out: list[str] = []
        cursor = 0
        for start, end, kind in spans:
            out.append(text[cursor:start])
            out.append(self._token_for(kind, text[start:end]))
            cursor = end
        out.append(text[cursor:])
        return "".join(out)

    def mask_value(self, value: Any) -> Any:
        if not self.enabled:
            return value
        if isinstance(value, str):
            return self.mask(value)
        if isinstance(value, list):
            return [self.mask_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.mask_value(v) for k, v in value.items()}
        return value

    def mask_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Mask every message that did not come from the model itself."""
        if not self.enabled:
            return messages
        out: list[dict[str, Any]] = []
        for message in messages:
            copy = dict(message)
            if message.get("role") != "assistant":
                copy["content"] = self._mask_content(message.get("content"))
            out.append(copy)
        return out

    def _mask_content(self, content: Any) -> Any:
        if isinstance(content, str):
            return self.mask(content)
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append({**part, "text": self.mask(str(part.get("text") or ""))})
                else:
                    parts.append(part)
            return parts
        return content

    def unmask(self, value: Any) -> Any:
        if not self.mapping:
            return value
        if isinstance(value, str):
            return self.unmask_text(value)
        if isinstance(value, list):
            return [self.unmask(v) for v in value]
        if isinstance(value, dict):
            return {k: self.unmask(v) for k, v in value.items()}
        return value

    def unmask_text(self, text: str) -> str:
        if not self.mapping or "[" not in text:
            return text

        def restore(match: re.Match[str]) -> str:
            token = f"[[{match.group(1)}]]"
            return self.mapping.get(token, match.group(0))

        return _LOOSE.sub(restore, text)

    def unmask_json_text(self, text: str) -> str:
        """Restore placeholders inside a JSON document (tool-call arguments) keeping it valid."""
        if not self.mapping or "[[" not in text:
            return text
        try:
            return json.dumps(self.unmask(json.loads(text)), ensure_ascii=False)
        except ValueError:
            return self.unmask_text(text)


class StreamUnmasker:
    """Restores placeholders in streamed text, holding back a chunk tail that may be cut mid-token."""

    def __init__(self, masker: Masker) -> None:
        self._masker = masker
        self._pending = ""

    def feed(self, chunk: str) -> str:
        if not self._masker.mapping:
            return chunk
        text = self._pending + chunk
        cut = text.rfind("[[")
        if cut == -1 and text.endswith("["):
            cut = len(text) - 1
        if cut != -1 and "]]" not in text[cut:] and len(text) - cut < 32:
            self._pending = text[cut:]
            text = text[:cut]
        else:
            self._pending = ""
        return self._masker.unmask_text(text)

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return self._masker.unmask_text(rest)


def placeholders(text: str) -> list[str]:
    return [f"[[{m}]]" for m in _PLACEHOLDER.findall(text)]
