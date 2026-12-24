"""scripts/vendor.py with real git: export, record, check and drift.

Most tests vendor a small Core repository made in tmp_path, so they do not depend on what this
checkout has committed; one vendors this checkout itself.
"""

import ast
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "vendor.py"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("resana_vendor", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vendor = _module()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git arguments
        [  # noqa: S607 - git from PATH, as scripts/vendor.py runs it
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Resana Core tests",
            "-c",
            "user.email=core-tests@resana.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _run(script: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - this interpreter running scripts/vendor.py
        [sys.executable, str(script), *args], capture_output=True, text=True, check=False, cwd=cwd
    )


@pytest.fixture
def core(tmp_path: Path) -> Path:
    repo = tmp_path / "resana-core"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, repo / "scripts" / "vendor.py")
    (repo / "pyproject.toml").write_text('[project]\nname = "resana-core"\nversion = "2.0.0"\n')
    (repo / "src" / "resana_core").mkdir(parents=True)
    (repo / "src" / "resana_core" / "main.py").write_text("app = 'core'\n")
    (repo / "alembic.ini").write_text("[alembic]\nscript_location = migrations\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Core 2.0.0")
    return repo


def test_the_script_runs_on_the_oldest_python_products_use() -> None:
    ast.parse(SCRIPT.read_text(encoding="utf-8"), filename=str(SCRIPT), feature_version=(3, 12))


def test_vendoring_this_checkout_records_its_head(tmp_path: Path) -> None:
    if not (ROOT / ".git").exists():
        pytest.skip("this Core copy is not a git checkout")
    copy = tmp_path / "fori" / "platform" / "core"
    record = vendor.vendor(ROOT, copy, "HEAD")
    assert record["package"] == "resana-core"
    assert record["commit"] == _git(ROOT, "rev-parse", "HEAD")
    assert record["version"] == vendor._version(ROOT)
    assert (record["sha256"], record["files"]) == vendor.tree_hash(copy)
    assert json.loads((copy / "VENDOR.json").read_text()) == record
    assert (copy / "src" / "resana_core" / "main.py").exists()
    assert (copy / "migrations" / "env.py").exists()
    checked = _run(SCRIPT, "--check", "--root", str(copy))
    assert checked.returncode == 0, checked.stderr
    assert str(record["sha256"])[:12] in checked.stdout


def test_a_product_vendors_core_and_its_ci_checks_the_copy(core: Path, tmp_path: Path) -> None:
    product = tmp_path / "fori"
    product.mkdir()
    done = _run(core / "scripts" / "vendor.py", str(product))
    assert done.returncode == 0, done.stderr
    copy = product / "platform" / "core"
    record = json.loads((copy / "VENDOR.json").read_text())
    assert record["commit"] == _git(core, "rev-parse", "HEAD")
    assert record["version"] == "2.0.0"
    assert record["files"] == 4
    assert "source" not in record

    ci = _run(Path("platform/core/scripts/vendor.py"), "--check", cwd=product)
    assert ci.returncode == 0, ci.stderr
    assert f"resana-core 2.0.0 ({record['commit'][:12]})" in ci.stdout


def test_check_fails_on_drift_and_names_the_changed_files(core: Path, tmp_path: Path) -> None:
    copy = tmp_path / "product" / "platform" / "core"
    vendor.vendor(core, copy, "HEAD")
    (copy / ".venv").mkdir()
    (copy / ".venv" / "local").write_text("tool output is not part of the copy")
    (copy / "src" / "resana_core" / "__pycache__").mkdir()
    (copy / "src" / "resana_core" / "__pycache__" / "main.cpython-312.pyc").write_bytes(b"\0")
    vendor.check(copy)

    main = copy / "src" / "resana_core" / "main.py"
    main.write_text(main.read_text() + "# a local edit\n")
    (copy / "src" / "resana_core" / "extra.py").write_text("x = 1\n")
    (copy / "alembic.ini").unlink()
    with pytest.raises(vendor.VendorError) as drift:
        vendor.check(copy, core)
    report = str(drift.value).splitlines()
    assert "drifted" in report[0]
    assert report[2:] == [
        "+ src/resana_core/extra.py",
        "- alembic.ini",
        "~ src/resana_core/main.py",
    ]

    failed = _run(copy / "scripts" / "vendor.py", "--check", "--core", str(core))
    assert failed.returncode == 1
    assert "~ src/resana_core/main.py" in failed.stderr

    vendor.vendor(core, copy, "HEAD")
    vendor.check(copy)
    assert not (copy / "src" / "resana_core" / "extra.py").exists()
    assert (copy / ".venv" / "local").exists(), "re-vendoring keeps local tool output"


def test_a_changed_version_is_drift_even_with_the_hash_rewritten(
    core: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "product" / "platform" / "core"
    vendor.vendor(core, copy, "HEAD")
    pyproject = copy / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("2.0.0", "2.0.1"))
    record = json.loads((copy / "VENDOR.json").read_text())
    record["sha256"] = vendor.tree_hash(copy)[0]
    (copy / "VENDOR.json").write_text(json.dumps(record))
    with pytest.raises(
        vendor.VendorError, match=re.escape("drifted from the vendored resana-core 2.0.0")
    ):
        vendor.check(copy)


def test_vendoring_exports_a_commit_never_the_working_tree(core: Path, tmp_path: Path) -> None:
    _git(core, "tag", "v2.0.0")
    first = _git(core, "rev-parse", "HEAD")
    (core / "src" / "resana_core" / "main.py").write_text("app = 'core 2.1'\n")
    (core / "pyproject.toml").write_text('[project]\nname = "resana-core"\nversion = "2.1.0"\n')
    _git(core, "commit", "-q", "-am", "Core 2.1.0")
    (core / "src" / "resana_core" / "main.py").write_text("app = 'uncommitted'\n")
    (core / "notes.txt").write_text("untracked")
    _git(
        core,
        "remote",
        "add",
        "origin",
        "https://ci-bot:not-a-secret@git.example.org/resana-core.git",
    )

    copy = tmp_path / "product" / "platform" / "core"
    record = vendor.vendor(core, copy, "HEAD")
    assert record["version"] == "2.1.0"
    assert (copy / "src" / "resana_core" / "main.py").read_text() == "app = 'core 2.1'\n"
    assert not (copy / "notes.txt").exists()
    assert record["source"] == "https://git.example.org/resana-core.git"

    record = vendor.vendor(core, copy, "v2.0.0")
    assert (record["commit"], record["version"]) == (first, "2.0.0")
    assert (copy / "src" / "resana_core" / "main.py").read_text() == "app = 'core'\n"
    vendor.check(copy)
    with pytest.raises(vendor.VendorError, match="rev-parse"):
        vendor.vendor(core, copy, "v9.9.9")


def test_vendoring_refuses_what_is_not_core(core: Path, tmp_path: Path) -> None:
    other = tmp_path / "product" / "platform" / "core"
    other.mkdir(parents=True)
    (other / "notes.txt").write_text("someone else's files")
    with pytest.raises(vendor.VendorError, match="pass --force"):
        vendor.vendor(core, other, "HEAD")
    assert (other / "notes.txt").exists()
    with pytest.raises(vendor.VendorError, match=re.escape("VENDOR.json is missing")):
        vendor.check(other)
    vendor.vendor(core, other, "HEAD", force=True)
    assert not (other / "notes.txt").exists()

    with pytest.raises(vendor.VendorError, match="outside the Core checkout"):
        vendor.vendor(core, core / "var" / "copy", "HEAD")

    (core / "pyproject.toml").write_text('[project]\nname = "kadr"\nversion = "1.0.0"\n')
    _git(core, "commit", "-q", "-am", "Not Core any more")
    with pytest.raises(vendor.VendorError, match="is not resana-core"):
        vendor.vendor(core, tmp_path / "elsewhere", "HEAD")
    assert not (tmp_path / "elsewhere").exists()
