"""``deploy/resana/product.yaml`` says what the code does: tools and their classes, scopes, the
events published and consumed, the quota keys the code reads."""

import re
from pathlib import Path

import yaml

from vaght_api.core_registration import load_manifest
from vaght_api.events.catalog import CONSUMED, EVENTS
from vaght_api.events.handlers import HANDLERS, TOPICS
from vaght_api.mcp.actions import WAITING
from vaght_api.mcp.tools import CATALOG
from vaght_api.security import ASSISTANT_SCOPES

REPO = Path(__file__).resolve().parents[4]
MANIFEST_PATH = REPO / "deploy" / "resana" / "product.yaml"
SRC = REPO / "apps" / "api" / "src" / "vaght_api"


def manifest() -> dict[str, object]:
    return yaml.safe_load(MANIFEST_PATH.read_text())


def test_every_tool_is_declared_with_the_class_the_code_enforces() -> None:
    declared = manifest()["tools"]
    assert declared == {name: authority.value for name, (authority, _) in CATALOG.items()}


def test_agent_scopes_are_the_scopes_of_the_tools() -> None:
    scopes = manifest()["scopes"]
    agent = {s["name"] for s in scopes if s.get("agent")}
    # a scope that waits for the user's yes is named, and only as long as it waits
    assert {scope for _, scope in CATALOG.values()} - agent == WAITING
    # and what the owner opened to Resana's own assistant stays closed to apps from outside
    assert {s["name"] for s in scopes if s.get("outside") is False} == ASSISTANT_SCOPES <= agent


def test_every_scope_the_routes_ask_for_is_in_the_manifest() -> None:
    declared = {s["name"] for s in manifest()["scopes"]}
    used = set(
        re.findall(
            r'"(vaght\.[a-z_]+:(?:read|write))"',
            "".join(p.read_text() for p in SRC.rglob("*.py") if "migrations" not in str(p)),
        )
    )
    assert used <= declared, used - declared
    assert declared - used <= {"vaght.ops:write"} or all(
        d in "".join(p.read_text() for p in SRC.rglob("*.py")) for d in declared
    )


def test_published_and_consumed_events_match_the_code() -> None:
    events = manifest()["events"]
    assert set(events["publishes"]) == set(EVENTS)
    assert set(events["consumes"]) == set(CONSUMED) == set(HANDLERS)
    # the consumer subscribes to the topic of each (the event minus its verb)
    assert {c.rsplit(".", 1)[0] for c in CONSUMED} <= set(TOPICS)


def test_quota_keys_the_code_reads_are_declared_and_every_plan_sets_them() -> None:
    data = manifest()
    declared = set(data["limits"])
    code = "".join(p.read_text() for p in (SRC / "services").glob("*.py"))
    read = set(re.findall(r'(?:limit_of|allows_flag)\([^"]*"([a-z_]+)"', code))
    assert read <= declared, read - declared
    for plan in data["plans"]:
        assert set(plan["limits"]) == declared, plan["id"]


def test_the_optional_registration_sends_the_same_file() -> None:
    sent = load_manifest(MANIFEST_PATH, env={})
    assert sent["id"] == "vaght"
    assert sent["mcp"]["url"].endswith("/mcp/")  # the gateway must not need a redirect
    assert sent["public_url"] == "http://localhost:3500"
