"""The development Core processes must load Vaght's actual service and OAuth registrations."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]


def test_runtime_product_registry_uses_the_mounted_vaght_manifest() -> None:
    base = yaml.safe_load((ROOT / "platform/core/deploy/compose/core.yaml").read_text())["services"]
    extra = yaml.safe_load((ROOT / "compose.core.yaml").read_text())["services"]
    assert (
        set(extra)
        == set(base)
        == {
            "core",
            "core-migrate",
            "core-worker",
            "core-scheduler",
            "core-agents",
        }
    )
    for name, override in extra.items():
        # A Compose environment override is a map merge. Keep all existing
        # connection, health check and delivery settings in the base file.
        assert set(override["environment"]) == {"CORE_PRODUCT_MANIFESTS"}
        merged = {**base[name]["environment"], **override["environment"]}
        assert merged.items() >= base[name]["environment"].items()
        folder = merged["CORE_PRODUCT_MANIFESTS"]
        assert override["volumes"] == [f"./deploy/resana:{folder}:ro"]
    manifest = yaml.safe_load((ROOT / "deploy/resana/product.yaml").read_text())
    assert manifest["id"] == "vaght"
    web = next(c for c in manifest["oidc_clients"] if c["client_id"] == "vaght-web")
    assert "http://localhost:3500/api/auth/callback" in web["redirect_uris"]
