"""Check a directory of event contracts against Resana's convention.

    python -m resana_core.tools.check_event_contracts contracts/events --manifest product.yaml

A product runs this in CI on its own ``contracts/events`` and the ``consumed/`` folder in it. Run
with no directory, it checks Core's own contracts (``resana_core/contracts/events``).

An event contract is one file per event type, ``<type>.json``: a JSON Schema 2020-12 for the whole
CloudEvent (docs/contract.md, "Event contracts"). For each one the checker:

- checks that the file is a valid 2020-12 schema with an ``$id``, and that every ``$ref`` in it
  resolves, against the file itself, the other contracts in the folder and Core's published
  schemas, with ``$defs`` only at the document root;
- checks that the envelope is Core's: a ``$ref`` to Core's envelope schema, or the envelope's
  attributes inlined exactly as Core publishes them;
- validates every example (at least one, each a whole event, formats checked), and checks that the
  schema pins ``type`` to the file's name and requires ``tenantid``;
- for the product's own contracts, checks that data carries no personal field
  (``resana_core.kit.events.FORBIDDEN_DATA_KEYS``) unless the manifest lists the type in
  ``events.public_data``.

With ``--manifest`` it also checks that every type the manifest publishes has a contract here,
every type it consumes (other than a pattern such as ``core.*``) one in ``consumed/``, and that no
contract is left for a type the manifest no longer names. Exit status 1 when anything is wrong.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urljoin

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from resana_core.kit.events import FORBIDDEN_DATA_KEYS

DIALECT = "https://json-schema.org/draft/2020-12/schema"
CORE_DIR = Path(__file__).resolve().parent.parent / "contracts" / "events"
BASE = "https://core.resana.ai/contracts/events/"
ENVELOPE = f"{BASE}cloudevent.json"
# Core's own events about the platform or a person rather than an org: tenantid is optional
PLATFORM_ENVELOPE = f"{BASE}platform-event.json"
# keywords that describe rather than constrain: an inlined envelope may word these its own way
ANNOTATIONS = frozenset({"title", "description", "$comment", "examples", "default", "deprecated"})
# Core's events whose data carries what a product's would not, as a manifest's public_data: the
# mail of an inbound address (Kadr's resume intake), and the addresses a DSR is matched on
CORE_PUBLIC_DATA = frozenset({"core.message.inbound_email", "core.dsr.requested"})

FORMATS = FormatChecker()


@FORMATS.checks("date-time", raises=ValueError)
def _date_time(value: object) -> bool:
    """RFC 3339: a date, a time and an offset (jsonschema checks it only with an extra package)."""
    if not isinstance(value, str):
        return True
    parsed = datetime.fromisoformat(value)
    return "T" in value.upper() and parsed.tzinfo is not None


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    checked: int = 0

    def add(self, path: Path, message: str) -> None:
        self.problems.append(f"{path}: {message}")


def is_event(path: Path) -> bool:
    """``kadr.job.published.json`` is an event contract; ``cloudevent.json`` a shared schema."""
    return len(path.stem.split(".")) >= 3


def core_schemas() -> dict[str, dict[str, Any]]:
    """Core's published schemas (the envelopes and every ``core.*`` event), by ``$id``."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(CORE_DIR.glob("*.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        found[str(schema["$id"])] = schema
    return found


def core_registry() -> Registry[Any]:
    """A ``$ref`` registry of Core's published schemas, to validate events against."""
    registry: Registry[Any] = Registry()
    for uri, schema in core_schemas().items():
        registry = registry.with_resource(uri, DRAFT202012.create_resource(schema))
    return registry


def _at(pointer: list[str | int]) -> str:
    return "/" + "/".join(str(p) for p in pointer) if pointer else "/"


def _walk(node: Any, pointer: list[str | int]) -> Iterator[tuple[list[str | int], Any]]:
    yield pointer, node
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk(value, [*pointer, key])
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk(value, [*pointer, index])


def _schemas(schema: dict[str, Any]) -> Iterator[tuple[list[str | int], dict[str, Any]]]:
    """Every subschema-shaped object, skipping example and constant values."""
    skip = {"examples", "const", "enum", "default"}
    for pointer, node in _walk(schema, []):
        if isinstance(node, dict) and not any(p in skip for p in pointer):
            yield pointer, node


def _refs(schema: dict[str, Any]) -> list[tuple[list[str | int], str]]:
    return [(p, n["$ref"]) for p, n in _schemas(schema) if isinstance(n.get("$ref"), str)]


def _in_data(pointer: list[str | int]) -> bool:
    """Whether a subschema describes event data: under ``properties/data`` or in ``$defs``."""
    if pointer and pointer[0] == "$defs":
        return True
    return any(pointer[i : i + 2] == ["properties", "data"] for i in range(len(pointer) - 1))


def _plain(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: _plain(v) for k, v in schema.items() if k not in ANNOTATIONS}
    if isinstance(schema, list):
        return [_plain(v) for v in schema]
    return schema


def _personal(data: Any, path: str = "data") -> list[str]:
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            if key in FORBIDDEN_DATA_KEYS:
                found.append(f"{path}.{key}")
            found.extend(_personal(value, f"{path}.{key}"))
    elif isinstance(data, list):
        for value in data:
            found.extend(_personal(value, f"{path}[]"))
    return found


def _manifest_events(manifest: Path) -> dict[str, list[str]]:
    spec = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    events = spec.get("events") or {}
    return {
        k: [str(t) for t in events.get(k) or []] for k in ("publishes", "consumes", "public_data")
    }


def check(directory: Path, *, manifest: Path | None = None) -> Report:
    report = Report()
    own = sorted(directory.glob("*.json"))
    consumed = sorted((directory / "consumed").glob("*.json"))
    events = _manifest_events(manifest) if manifest else None
    public = set(CORE_PUBLIC_DATA) | set((events or {}).get("public_data", []))

    loaded: dict[Path, dict[str, Any]] = {}
    for path in [*own, *consumed]:
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            report.add(path, f"not JSON: {exc}")
            continue
        if not isinstance(schema, dict):
            report.add(path, "a contract is a JSON object (a JSON Schema)")
            continue
        loaded[path] = schema

    registry = core_registry()
    for path, schema in loaded.items():
        given = schema.get("$id")
        uri = given if isinstance(given, str) else path.resolve().as_uri()
        registry = registry.with_resource(uri, DRAFT202012.create_resource(schema))

    for path, schema in loaded.items():
        if not is_event(path):
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                report.add(path, f"not a valid JSON Schema 2020-12: {exc.message}")
            continue
        report.checked += 1
        own_file = path.parent == directory
        _contract(report, path, schema, registry, personal=own_file and path.stem not in public)

    if events is not None:
        mine = {p.stem for p in own if is_event(p)}
        for name in sorted(set(events["publishes"]) - mine):
            report.add(directory / f"{name}.json", "missing: the manifest publishes this event")
        for name in sorted(mine - set(events["publishes"])):
            report.add(directory / f"{name}.json", "the manifest does not publish this event")
        theirs = {p.stem for p in consumed if is_event(p)}
        for name in events["consumes"]:
            if "*" not in name and name not in theirs:
                report.add(
                    directory / "consumed" / f"{name}.json",
                    "missing: the manifest consumes this event; copy its publisher's contract",
                )
        for name in sorted(theirs):
            if not any(fnmatch(name, pattern) for pattern in events["consumes"]):
                report.add(
                    directory / "consumed" / f"{name}.json",
                    "the manifest does not consume this event",
                )
    return report


def _contract(
    report: Report,
    path: Path,
    schema: dict[str, Any],
    registry: Registry[Any],
    *,
    personal: bool,
) -> None:
    event_type = path.stem
    if schema.get("$schema") != DIALECT:
        report.add(path, f"$schema must be {DIALECT}")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        report.add(path, f"not a valid JSON Schema 2020-12: {exc.message}")
        return
    base = schema.get("$id")
    if not isinstance(base, str) or not base:
        report.add(path, "$id is missing: name the contract by the URL it is published at")
        base = path.resolve().as_uri()

    for pointer, node in _schemas(schema):
        if pointer and ("$defs" in node or "definitions" in node):
            report.add(
                path,
                f"{_at(pointer)}: $defs belong at the document root, where #/$defs/... points",
            )
    resolver = registry.resolver(base_uri=base)
    targets: set[str] = set()
    for pointer, ref in _refs(schema):
        try:
            resolver.lookup(ref)
        except Unresolvable:
            report.add(path, f"{_at(pointer)}: $ref {ref!r} does not resolve")
        targets.add(urldefrag(urljoin(base, ref))[0])

    platform = PLATFORM_ENVELOPE in targets
    if platform and not event_type.startswith("core."):
        report.add(path, "only Core's own platform events may leave tenantid out")
    if ENVELOPE not in targets and not platform:
        _inline_envelope(report, path, schema, registry)

    examples = schema.get("examples")
    if not isinstance(examples, list) or not examples:
        report.add(path, "examples: give at least one whole event, which must validate")
        return
    validator = Draft202012Validator(schema, registry=registry, format_checker=FORMATS)
    valid: list[dict[str, Any]] = []
    for index, example in enumerate(examples):
        try:
            errors = sorted(validator.iter_errors(example), key=lambda e: list(e.absolute_path))
        except Unresolvable as exc:
            ref = getattr(exc, "ref", "a $ref")
            report.add(path, f"examples[{index}]: not validated: {ref!r} does not resolve")
            errors = None
        for error in (errors or [])[:5]:
            where = _at(list(error.absolute_path))
            report.add(path, f"examples[{index}]{where}: {error.message}")
        if not isinstance(example, dict):
            continue
        if example.get("type") != event_type:
            report.add(
                path, f"examples[{index}]: type is {example.get('type')!r}, not {event_type}"
            )
        if personal:
            for field_path in _personal(example.get("data")):
                report.add(path, f"examples[{index}]: {field_path} is a personal field")
        if errors == []:
            valid.append(example)
    if personal:
        for pointer, node in _schemas(schema):
            names = node.get("properties")
            if not isinstance(names, dict) or not _in_data(pointer):
                continue
            for name in sorted(set(names) & FORBIDDEN_DATA_KEYS):
                report.add(
                    path,
                    f"{_at([*pointer, 'properties', name])}: {name} is a personal field; event "
                    "data carries ids and refs (a public advert is listed in events.public_data)",
                )
    if valid:
        first = valid[0]
        if validator.is_valid({**first, "type": f"{event_type}_other"}):
            report.add(path, f"type is not pinned: require it to be {event_type!r} (const)")
        if not platform and validator.is_valid({k: v for k, v in first.items() if k != "tenantid"}):
            report.add(path, "tenantid is not required")


def _inline_envelope(
    report: Report, path: Path, schema: dict[str, Any], registry: Registry[Any]
) -> None:
    envelope = registry.contents(ENVELOPE)
    if not isinstance(envelope, dict):
        raise TypeError(f"{ENVELOPE} is not a JSON object")
    given = schema.get("properties")
    properties: dict[str, Any] = given if isinstance(given, dict) else {}
    for name, expected in envelope["properties"].items():
        if name in ("type", "data"):
            continue
        got = properties.get(name)
        if got is None:
            report.add(path, f"the envelope attribute {name} is missing ($ref {ENVELOPE})")
        elif _plain(got) != _plain(expected):
            report.add(
                path,
                f"properties/{name} is not Core's envelope ({ENVELOPE}): "
                f"{json.dumps(_plain(expected), sort_keys=True)}",
            )
    missing = sorted(set(envelope["required"]) - set(schema.get("required") or []))
    if missing:
        report.add(path, f"required lacks the envelope's {', '.join(missing)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m resana_core.tools.check_event_contracts",
        description="Check event contracts against Resana's convention (docs/contract.md).",
    )
    parser.add_argument(
        "directory", type=Path, nargs="?", default=CORE_DIR, help="contracts/events of a product"
    )
    parser.add_argument("--manifest", type=Path, help="the product's manifest (product.yaml)")
    args = parser.parse_args(argv)
    if not args.directory.is_dir():
        print(f"{args.directory}: not a directory", file=sys.stderr)
        return 2
    report = check(args.directory, manifest=args.manifest)
    for problem in report.problems:
        print(problem)
    print(
        f"{report.checked} event contracts checked, {len(report.problems)} problems",
        file=sys.stderr,
    )
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
