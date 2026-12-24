"""The event contract convention (docs/contract.md, Event contracts) and its checker."""

import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from resana_core.tools import check_event_contracts as checker

SRC = Path(checker.__file__).resolve().parents[1]
CORE = checker.CORE_DIR
TYPE = "acme.thing.happened"
ID = "https://acme.example/contracts/events/acme.thing.happened.json"


def _contract() -> dict[str, Any]:
    """A product contract the way the convention wants it."""
    return {
        "$schema": checker.DIALECT,
        "$id": ID,
        "title": TYPE,
        "allOf": [{"$ref": checker.ENVELOPE}],
        "$defs": {"ThingRef": {"type": "string", "pattern": "^thg_"}},
        "properties": {
            "type": {"const": TYPE},
            "data": {
                "type": "object",
                "additionalProperties": False,
                "required": ["thing_id", "org_id"],
                "properties": {
                    "thing_id": {"$ref": "#/$defs/ThingRef"},
                    "org_id": {"type": "string"},
                },
            },
        },
        "examples": [
            {
                "specversion": "1.0",
                "id": "evt_1",
                "source": "https://acme.example",
                "type": TYPE,
                "subject": "thg_1",
                "time": "2026-12-09T10:00:00+00:00",
                "datacontenttype": "application/json",
                "tenantid": "org_1",
                "data": {"thing_id": "thg_1", "org_id": "org_1"},
            }
        ],
    }


def _write(directory: Path, schema: dict[str, Any], name: str = TYPE) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    return path


def _problems(directory: Path, manifest: Path | None = None) -> list[str]:
    return checker.check(directory, manifest=manifest).problems


def _manifest(tmp_path: Path, **events: list[str]) -> Path:
    path = tmp_path / "product.yaml"
    path.write_text(yaml.safe_dump({"id": "acme", "events": events}), encoding="utf-8")
    return path


def test_cores_own_contracts_pass() -> None:
    report = checker.check(CORE)
    assert report.problems == []
    assert report.checked == len(list(CORE.glob("core.*.json")))


def test_every_event_core_emits_has_a_contract() -> None:
    literal = re.compile(r"[\"'](core(?:\.[a-z_]+){2,3})[\"']")
    emitted = {
        match
        for path in SRC.rglob("*.py")
        for match in literal.findall(path.read_text(encoding="utf-8"))
    }
    published = {path.stem for path in CORE.glob("core.*.json")}
    assert emitted - published == set(), "an event Core emits has no contract"
    assert published - emitted == set(), "a contract names an event Core never emits"


def test_the_envelopes_differ_only_in_whether_tenantid_is_required() -> None:
    org = json.loads((CORE / "cloudevent.json").read_text(encoding="utf-8"))
    platform = json.loads((CORE / "platform-event.json").read_text(encoding="utf-8"))
    assert org["properties"] == platform["properties"]
    assert set(org["required"]) - set(platform["required"]) == {"tenantid"}
    assert set(platform["required"]) <= set(org["required"])
    for schema in (org, platform):
        assert schema["$id"].startswith(checker.BASE)


def test_a_contract_that_follows_the_convention_passes(tmp_path: Path) -> None:
    _write(tmp_path, _contract())
    assert _problems(tmp_path) == []


def test_an_inlined_envelope_must_match_cores(tmp_path: Path) -> None:
    envelope = json.loads((CORE / "cloudevent.json").read_text(encoding="utf-8"))
    schema = _contract()
    del schema["allOf"]
    schema["type"] = "object"
    schema["required"] = list(envelope["required"])
    schema["properties"] = {
        **copy.deepcopy(envelope["properties"]),
        **schema["properties"],
    }
    # descriptions are the product's own to word
    schema["properties"]["id"]["description"] = "Acme's event id."
    _write(tmp_path, schema)
    assert _problems(tmp_path) == []

    schema["properties"]["source"] = {"const": "acme"}
    schema["examples"][0]["source"] = "acme"
    schema["required"].remove("tenantid")
    _write(tmp_path, schema)
    problems = _problems(tmp_path)
    assert any("properties/source is not Core's envelope" in p for p in problems), problems
    assert any("required lacks the envelope's tenantid" in p for p in problems), problems
    assert any(p.endswith("tenantid is not required") for p in problems), problems


def test_defs_inside_data_with_a_root_ref_are_refused(tmp_path: Path) -> None:
    schema = _contract()
    schema["properties"]["data"]["$defs"] = schema.pop("$defs")
    _write(tmp_path, schema)
    problems = _problems(tmp_path)
    assert any("/properties/data: $defs belong at the document root" in p for p in problems)
    assert any("$ref '#/$defs/ThingRef' does not resolve" in p for p in problems), problems


def test_a_ref_that_resolves_nowhere_is_named(tmp_path: Path) -> None:
    schema = _contract()
    schema["properties"]["data"]["properties"]["thing_id"] = {"$ref": "things.json#/$defs/Ref"}
    _write(tmp_path, schema)
    problems = _problems(tmp_path)
    assert any(
        "/properties/data/properties/thing_id: $ref 'things.json#/$defs/Ref' does not resolve" in p
        for p in problems
    )
    assert any(
        "examples[0]: not validated: 'things.json#/$defs/Ref' does not resolve" in p
        for p in problems
    )


def test_examples_are_required_and_must_validate(tmp_path: Path) -> None:
    schema = _contract()
    schema["examples"] = []
    _write(tmp_path, schema)
    assert any("examples: give at least one whole event" in p for p in _problems(tmp_path))

    schema = _contract()
    example = schema["examples"][0]
    example["data"] = {"thing_id": "nope"}
    example["time"] = "2026-12-09 10:00"
    _write(tmp_path, schema)
    problems = _problems(tmp_path)
    assert any("examples[0]/data/thing_id" in p for p in problems), problems
    assert any("'org_id' is a required property" in p for p in problems), problems
    assert any("examples[0]/time: '2026-12-09 10:00' is not a 'date-time'" in p for p in problems)


def test_type_must_be_pinned_to_the_file_name(tmp_path: Path) -> None:
    _write(tmp_path, _contract(), name="acme.thing.renamed")
    assert any(
        "examples[0]: type is 'acme.thing.happened', not acme.thing.renamed" in p
        for p in _problems(tmp_path)
    )
    schema = _contract()
    del schema["properties"]["type"]
    shutil.rmtree(tmp_path)
    _write(tmp_path, schema)
    assert any("type is not pinned" in p for p in _problems(tmp_path))


def test_only_cores_platform_events_may_leave_tenantid_out(tmp_path: Path) -> None:
    schema = _contract()
    schema["allOf"] = [{"$ref": checker.PLATFORM_ENVELOPE}]
    _write(tmp_path, schema)
    assert any(
        "only Core's own platform events may leave tenantid out" in p for p in _problems(tmp_path)
    )


def test_data_carries_no_personal_field_unless_the_manifest_says_public(tmp_path: Path) -> None:
    schema = _contract()
    schema["properties"]["data"]["properties"]["email"] = {"type": "string"}
    schema["examples"][0]["data"]["email"] = "someone@acme.example"
    _write(tmp_path, schema)
    problems = _problems(tmp_path)
    assert any(
        "/properties/data/properties/email: email is a personal field" in p for p in problems
    )
    assert any("examples[0]: data.email is a personal field" in p for p in problems)

    public = _manifest(tmp_path, publishes=[TYPE], public_data=[TYPE])
    assert _problems(tmp_path, public) == []


def test_a_data_only_schema_is_not_a_contract(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "$schema": checker.DIALECT,
            "$id": ID,
            "type": "object",
            "required": ["thing_id"],
            "properties": {"thing_id": {"type": "string"}},
            "examples": [{"thing_id": "thg_1"}],
        },
    )
    problems = _problems(tmp_path)
    for attribute in ("specversion", "id", "time", "tenantid"):
        assert any(f"the envelope attribute {attribute} is missing" in p for p in problems)
    assert any("examples[0]: type is None" in p for p in problems), problems


def test_the_manifest_and_the_contracts_name_the_same_events(tmp_path: Path) -> None:
    events = tmp_path / "contracts" / "events"
    _write(events, _contract())
    stale = _contract()
    stale["$id"] = ID.replace("happened", "vanished")
    stale["properties"]["type"]["const"] = "acme.thing.vanished"
    stale["examples"][0]["type"] = "acme.thing.vanished"
    _write(events, stale, name="acme.thing.vanished")
    consumed = events / "consumed"
    consumed.mkdir()
    shutil.copy(CORE / "core.message.failed.json", consumed)
    shutil.copy(CORE / "core.job.closed.json", consumed)

    manifest = _manifest(
        tmp_path,
        publishes=[TYPE, "acme.thing.counted"],
        consumes=["core.message.*", "kadr.application.received"],
    )
    problems = sorted(p.removeprefix(f"{events}/") for p in _problems(events, manifest))
    assert problems == [
        "acme.thing.counted.json: missing: the manifest publishes this event",
        "acme.thing.vanished.json: the manifest does not publish this event",
        "consumed/core.job.closed.json: the manifest does not consume this event",
        "consumed/kadr.application.received.json: missing: the manifest consumes this event; "
        "copy its publisher's contract",
    ]


def test_the_command_exits_non_zero_on_a_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert checker.main([]) == 0
    assert "event contracts checked, 0 problems" in capsys.readouterr().err

    schema = _contract()
    schema["examples"] = []
    _write(tmp_path, schema)
    assert checker.main([str(tmp_path)]) == 1
    assert "examples: give at least one whole event" in capsys.readouterr().out
    assert checker.main([str(tmp_path / "nowhere")]) == 2
