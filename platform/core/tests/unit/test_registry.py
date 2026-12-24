from pathlib import Path

import pytest

from resana_core import registry
from resana_core.kit.events import (
    EventContractError,
    PersonalDataInEventError,
    product_event,
    topic_for,
)

PRODUCTS = Path(__file__).resolve().parents[2] / "deploy" / "products"


def test_every_hire_product_has_a_valid_manifest() -> None:
    manifests = {m.id: m for m in registry.load_dir(PRODUCTS, env={})}
    assert set(manifests) == {"kadr", "ahanroba", "fori", "moaref", "pazira", "niroo"}
    for manifest in manifests.values():
        assert manifest.mcp is not None
        assert manifest.mcp.url.endswith("/mcp")
        assert manifest.events.publishes
        assert any("client_credentials" in c.grant_types for c in manifest.oidc_clients)
        assert any("authorization_code" in c.grant_types for c in manifest.oidc_clients)
        assert set(manifest.tools.values()) <= {"read", "write", "outward", "critical"}


def test_variables_expand_with_defaults_and_overrides() -> None:
    assert registry.expand("${X:-http://a}/cb", {}) == "http://a/cb"
    assert registry.expand("${X:-http://a}/cb", {"X": "https://b"}) == "https://b/cb"
    with pytest.raises(registry.ManifestError, match="Y"):
        registry.expand("${Y}/cb", {})


def test_manifest_scopes_and_events_must_be_namespaced() -> None:
    with pytest.raises(registry.ManifestError, match="must start with"):
        registry.parse_manifest(
            {"id": "acme", "name": {"en": "A", "fa": "ا"}, "scopes": ["kadr.jobs:read"]}
        )
    with pytest.raises(registry.ManifestError, match="must start with"):
        registry.parse_manifest(
            {
                "id": "acme",
                "name": {"en": "A", "fa": "ا"},
                "events": {"publishes": ["kadr.job.published"]},
            }
        )
    with pytest.raises(registry.ManifestError):
        registry.parse_manifest({"id": "core", "name": {"en": "C", "fa": "ک"}})


def test_public_clients_cannot_use_client_credentials() -> None:
    with pytest.raises(registry.ManifestError, match="public client"):
        registry.parse_manifest(
            {
                "id": "acme",
                "name": {"en": "A", "fa": "ا"},
                "oidc_clients": [
                    {
                        "client_id": "acme-web",
                        "type": "public",
                        "grant_types": ["client_credentials"],
                    }
                ],
            }
        )


def test_client_kinds_and_secret_variables() -> None:
    kadr = registry.load_file(PRODUCTS / "kadr.yaml", env={})
    kinds = {c.client_id: c.kind for c in kadr.oidc_clients}
    assert kinds == {
        "kadr-web": "web",
        "kadr": "service",
        "kadr-publisher": "service",
        "kadr-intake": "service",
        "kadr-screening": "service",
    }
    web = kadr.oidc_clients[0]
    assert web.secret_variable() == "CORE_CLIENT_SECRET_KADR_WEB"
    assert web.redirect_uris == ["http://localhost:3000/api/auth/callback"]


def test_legacy_kadr_registration_keeps_operator_fields() -> None:
    file_manifest = registry.load_file(PRODUCTS / "kadr.yaml", env={})

    class Stored:
        manifest = file_manifest.model_dump(mode="json")

    body = {
        "name_fa": "کادر",
        "name_en": "Kadr",
        "app_url": "https://kadr.resana.ai",
        "webhook_events": ["kadr.job.published", "kadr.job.closed"],
        "scopes": [{"name": "kadr.jobs:read", "description_en": "See jobs", "staff_only": False}],
        "agent_scopes": ["kadr.jobs:read"],
        "limits": {"seats": {"fa": "اعضا", "en": "Seats", "kind": "count"}},
        "plans": [{"id": "kadr-free", "default": True, "limits": {"seats": 3}}],
    }
    merged = registry.from_legacy("kadr", body, Stored())  # type: ignore[arg-type]
    assert merged.public_url == "https://kadr.resana.ai"
    assert merged.mcp == file_manifest.mcp
    assert merged.scope_names() == ["kadr.jobs:read"]
    assert merged.scope_specs()[0].agent is True
    assert "kadr.offer.sent" in merged.events.publishes
    assert merged.published_webhook_events() == ["kadr.job.published", "kadr.job.closed"]


def test_scope_globs() -> None:
    assert registry.scope_allowed("kadr.jobs:read", ["platform", "kadr.*"])
    assert not registry.scope_allowed("fori.jobs:read", ["platform", "kadr.*"])
    assert registry.scope_allowed("platform", ["platform"])


def test_tool_classes_come_from_the_manifest_then_annotations() -> None:
    reg = registry.Registry()
    reg.products["kadr"] = registry.ProductEntry(
        id="kadr",
        name={"en": "Kadr", "fa": "کادر"},
        public_url=None,
        api_url=None,
        mcp={},
        scopes=[],
        publishes=["kadr.job.published"],
        consumes=["core.*"],
        public_data=[],
        tools={"send_offer": "outward"},
        agents=[],
    )
    assert reg.tool_class("kadr", "send_offer", {"readOnlyHint": True}) == "outward"
    assert reg.tool_class("kadr", "list_jobs", {"readOnlyHint": True}) == "read"
    assert reg.tool_class("kadr", "wipe", {"destructiveHint": True}) == "critical"
    assert reg.tool_class("kadr", "email", {"openWorldHint": True}) == "outward"
    assert reg.tool_class("kadr", "edit", {}) == "write"
    assert reg.owner_of("kadr.job.published") is not None
    assert reg.owner_of("kadr.job.deleted") is None
    assert reg.consumers_of("core.job.closed") == ["kadr"]


def test_product_events_are_checked_against_the_declaration() -> None:
    topic, key, event = product_event(
        "fori.application.received",
        source="fori/api",
        tenant_id="org_1",
        key="app_1",
        data={"application_id": "app_1"},
        declared=["fori.application.received"],
    )
    assert (topic, key, event.tenantid) == ("fori.application", "app_1", "org_1")
    with pytest.raises(EventContractError):
        product_event(
            "fori.application.deleted",
            source="fori/api",
            tenant_id=None,
            key="k",
            data={},
            declared=["fori.application.received"],
        )
    with pytest.raises(PersonalDataInEventError):
        product_event(
            "fori.application.received",
            source="fori/api",
            tenant_id=None,
            key="k",
            data={"email": "a@b.c"},
            declared=["fori.application.received"],
        )
    with pytest.raises(EventContractError):
        topic_for("fori")
