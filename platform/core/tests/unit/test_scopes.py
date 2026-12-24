import subprocess
import sys
from pathlib import Path

import pytest

from resana_core import registry, scopes

PRODUCTS = Path(__file__).resolve().parents[2] / "deploy" / "products"


def test_write_includes_read() -> None:
    assert scopes.held(["core.jobs:write"]) >= {"core.jobs:write", "core.jobs:read"}
    assert scopes.missing(["core.jobs:read"], ["core.jobs:write"]) == []
    assert scopes.missing(["core.jobs:write"], ["core.jobs:read"]) == ["core.jobs:write"]
    assert scopes.missing(["core.ai:use"], ["core.ai:write"]) == ["core.ai:use"]


def test_defaults_are_the_listed_core_scopes_but_staff_only_ones() -> None:
    listed = ["platform", "kadr.*", "core.admin", "core.jobs:write", "core.me:read"]
    assert scopes.listed(listed) == ["core.me:read", "core.admin", "core.jobs:write"]
    assert scopes.defaults(listed) == ["core.me:read", "core.jobs:write"]
    assert scopes.listed(["core.*"]) == []
    # a request that names no core scope gets the defaults; one that names some gets those
    assert scopes.with_defaults(["platform"], listed) == [
        "platform",
        "core.me:read",
        "core.jobs:write",
    ]
    assert scopes.with_defaults(["platform", "core.jobs:read"], listed) == [
        "platform",
        "core.jobs:read",
    ]
    assert scopes.may_hold("core.jobs:read", listed)
    assert scopes.may_hold("core.admin", listed)
    assert not scopes.may_hold("core.outreach:write", listed)


def test_routes_and_tools_name_known_scopes() -> None:
    for (method, path), needed in scopes.ROUTE_SCOPES.items():
        assert method in {"GET", "POST", "PUT", "PATCH", "DELETE"}
        assert path.startswith(scopes.PREFIX)
        assert set(needed) <= set(scopes.CORE_SCOPES), (method, path)
    assert scopes.required("HEAD", f"{scopes.PREFIX}/me") == ("core.me:read",)
    assert scopes.required("GET", f"{scopes.PREFIX}/nowhere") is None
    assert scopes.security("GET", f"{scopes.PREFIX}/plans") == []
    assert scopes.security("GET", f"{scopes.PREFIX}/ai/prompts/{{prompt_id}}") == [
        {"oauth2": ["core.ai:read"]}
    ]
    assert scopes.security("GET", f"{scopes.PREFIX}/files/{{file_id}}/content") == [
        {},
        {"oauth2": ["core.files:read"]},
    ]
    assert all(name.startswith("core.") for name in scopes.TOOL_SCOPES)
    for name, (en, fa) in scopes.CORE_SCOPES.items():
        assert name.startswith("core.")
        assert en
        assert fa


def test_manifest_clients_list_only_known_core_scopes() -> None:
    raw = {
        "id": "acme",
        "name": {"en": "Acme", "fa": "اکمی"},
        "oidc_clients": [
            {
                "client_id": "acme-api",
                "grant_types": ["client_credentials"],
                "scopes": ["platform", "core.jobs:write", "core.jobs:publish"],
            }
        ],
    }
    with pytest.raises(
        registry.ManifestError, match=r"unknown core scopes \['core.jobs:publish'\]"
    ):
        registry.parse_manifest(raw)
    raw["oidc_clients"][0]["scopes"] = ["platform", "core.jobs:write"]
    assert registry.parse_manifest(raw).oidc_clients[0].scopes == ["platform", "core.jobs:write"]


def test_every_product_client_that_reaches_the_platform_lists_core_scopes() -> None:
    for manifest in registry.load_dir(PRODUCTS, env={}):
        for client in manifest.oidc_clients:
            core = scopes.listed(client.scopes)
            if "platform" in client.scopes or client.kind != "service":
                assert core, (manifest.id, client.client_id)
            assert "core.admin" not in core or client.kind != "service", client.client_id


def test_the_contract_lists_the_same_scopes() -> None:
    contract = (PRODUCTS.parents[1] / "docs" / "contract.md").read_text(encoding="utf-8")
    missing = []
    for (method, path), needed in scopes.ROUTE_SCOPES.items():
        cell = ", ".join(f"`{n}`" for n in needed) or "none"
        if (method, path) in scopes.SIGNED:
            cell += " (or a signed link)"
        row = f"| {method} | `{path.removeprefix(scopes.PREFIX)}` | {cell} |"
        if row not in contract:
            missing.append(row)
    for tool, scope in scopes.TOOL_SCOPES.items():
        if f"| `{tool}` | `{scope}` |" not in contract:
            missing.append(tool)
    missing.extend(name for name in scopes.CORE_SCOPES if f"| `{name}` |" not in contract)
    assert not missing, "docs/contract.md (Scopes) is out of date:\n" + "\n".join(missing)


def test_dev_manifests_list_no_core_scope_no_call_can_use() -> None:
    for manifest in registry.load_dir(PRODUCTS, env={}):
        assert registry.over_grants(manifest) == [], manifest.id


def test_over_grants_are_named() -> None:
    manifest = registry.parse_manifest(
        {
            "id": "overgrant",
            "name": {"en": "Over", "fa": "زیاد"},
            "oidc_clients": [
                {
                    "client_id": "overgrant-api",
                    "grant_types": ["client_credentials"],
                    "scopes": ["platform", "core.jobs:read", "core.jobs:write", "core.me:read"],
                },
                {
                    "client_id": "overgrant-web",
                    "type": "public",
                    "redirect_uris": ["http://localhost/cb"],
                    "scopes": ["openid", "core.me:write", "core.admin"],
                },
            ],
        }
    )
    assert registry.over_grants(manifest) == [
        "overgrant/overgrant-api: core.jobs:read is included in core.jobs:write",
        "overgrant/overgrant-api: core.me:read acts for a person; a service has none",
    ]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed git arguments
        [  # noqa: S607 - git from PATH, as scripts/sync_manifests.py runs it
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Resana Core tests",
            "-c",
            "user.email=core-tests@resana.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
    )


def test_sync_copies_a_products_committed_manifest_and_checks_for_drift(tmp_path: Path) -> None:
    repo = tmp_path / "fori"
    (repo / "deploy" / "resana").mkdir(parents=True)
    own = repo / "deploy" / "resana" / "product.yaml"
    own.write_bytes((PRODUCTS / "fori.yaml").read_bytes())
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "manifest")
    own.write_text("id: not-committed\n", encoding="utf-8")  # the working tree is not the commit
    dest = tmp_path / "deploy" / "products"
    dest.mkdir(parents=True)
    script = PRODUCTS.parents[1] / "scripts" / "sync_manifests.py"

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - this repository's own script
            [sys.executable, str(script), "--dest", str(dest), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    assert run("--check", f"{repo}@HEAD").returncode == 1  # no copy yet
    copied = run(f"{repo}@HEAD")
    assert copied.returncode == 0, copied.stderr
    assert (dest / "fori.yaml").read_bytes() == (PRODUCTS / "fori.yaml").read_bytes()
    assert run("--check", f"{repo}@HEAD").returncode == 0
    (dest / "fori.yaml").write_bytes((PRODUCTS / "fori.yaml").read_bytes() + b"# drift\n")
    drifted = run("--check", f"{repo}@HEAD")
    assert drifted.returncode == 1
    assert "differs" in drifted.stderr
    assert "-# drift" in drifted.stderr
    assert "+# drift" not in drifted.stderr
    broken = run(str(repo))  # the uncommitted file is not a valid manifest
    assert broken.returncode == 1
    assert "invalid product manifest" in broken.stderr or "not-committed" in broken.stderr
