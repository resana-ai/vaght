#!/usr/bin/env python3
"""Vendor Resana Core into a product, and check a vendored copy for drift.

Every product carries the same Core at ``platform/core`` (see docs/design/core-v2.md). The copy is
exported from a Core commit, never from a working tree, and ``VENDOR.json`` records that commit,
the package version and a SHA-256 hash of the whole tree. The hash covers every file's path and
bytes in path order, the same scheme as ``@resana/ui``'s ``vendor-hash.mjs``.

    # from a Core checkout: export HEAD (or --ref) into ../fori/platform/core
    python scripts/vendor.py ../fori
    python scripts/vendor.py --dest ../fori/platform/core --ref v2.1.0

    # in a product's CI: fail if platform/core differs from what VENDOR.json records
    python platform/core/scripts/vendor.py --check
    python platform/core/scripts/vendor.py --check --core ../resana-core   # name the changed files

Standard library only, so product CI can run it with any Python 3.12+.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

PACKAGE = "resana-core"
VENDOR_FILE = "VENDOR.json"
DEFAULT_PLACE = Path("platform") / "core"
# Local tool output that may sit inside a vendored copy; never part of the hash, never deleted.
SKIP = frozenset(
    {
        VENDOR_FILE,
        ".venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".coverage",
        "coverage.xml",
        "var",
    }
)


class VendorError(Exception):
    pass


def _files(root: Path) -> list[str]:
    found: list[str] = []
    for current, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in names:
            if name in SKIP or name.endswith((".pyc", ".pyo")):
                continue
            found.append((Path(current) / name).relative_to(root).as_posix())
    return sorted(found)


def _content(path: Path) -> bytes:
    return os.readlink(path).encode() if path.is_symlink() else path.read_bytes()


def tree_hash(root: Path) -> tuple[str, int]:
    """SHA-256 over ``path NUL bytes NUL`` of every file, in path order."""
    digest = hashlib.sha256()
    files = _files(root)
    for relative in files:
        digest.update(relative.encode())
        digest.update(b"\0")
        digest.update(_content(root / relative))
        digest.update(b"\0")
    return digest.hexdigest(), len(files)


def _git(core: Path, *args: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "-C", str(core), *args], check=True, capture_output=True
        ).stdout
    except FileNotFoundError as exc:
        raise VendorError("git is not installed") from exc
    except subprocess.CalledProcessError as exc:
        raise VendorError(f"git {' '.join(args)} failed: {exc.stderr.decode().strip()}") from exc


def _export(core: Path, commit: str, into: Path) -> None:
    archive = _git(core, "archive", "--format=tar", commit)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(into, filter="data")


def _version(root: Path) -> str:
    with (root / "pyproject.toml").open("rb") as handle:
        project = tomllib.load(handle)["project"]
    if project.get("name") != PACKAGE:
        raise VendorError(f"{root} is not {PACKAGE} (pyproject name {project.get('name')!r})")
    return str(project["version"])


def _source(core: Path) -> str | None:
    try:
        url = _git(core, "remote", "get-url", "origin").decode().strip()
    except VendorError:
        return None
    return re.sub(r"//[^/@]*@", "//", url) or None


def _clear(dest: Path) -> None:
    """Empty a previous copy, keeping local tool output (virtualenvs, caches)."""
    for entry in dest.iterdir():
        if entry.name in SKIP and entry.name != VENDOR_FILE:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def vendor(core: Path, dest: Path, ref: str, *, force: bool = False) -> dict[str, object]:
    core, dest = core.resolve(), dest.resolve()
    if dest == core or core in dest.parents:
        raise VendorError("the destination must be outside the Core checkout")
    if dest.exists() and any(dest.iterdir()) and not force:
        has_core = (dest / "pyproject.toml").exists() and _is_core(dest)
        if not has_core:
            raise VendorError(
                f"{dest} is not empty and holds no {PACKAGE}; pass --force to replace"
            )
    commit = _git(core, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    with tempfile.TemporaryDirectory(prefix="resana-core-") as staging:
        exported = Path(staging) / "core"
        exported.mkdir()
        _export(core, commit, exported)
        version = _version(exported)
        digest, count = tree_hash(exported)
        dest.mkdir(parents=True, exist_ok=True)
        _clear(dest)
        for entry in exported.iterdir():
            shutil.move(str(entry), dest / entry.name)
    copied, copied_count = tree_hash(dest)
    if (copied, copied_count) != (digest, count):
        raise VendorError("the copy does not match the export; check the destination's filesystem")
    record: dict[str, object] = {"package": PACKAGE, "version": version, "commit": commit}
    source = _source(core)
    if source:
        record["source"] = source
    record |= {"sha256": digest, "files": count}
    (dest / VENDOR_FILE).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def _is_core(root: Path) -> bool:
    try:
        _version(root)
    except (VendorError, KeyError, OSError, tomllib.TOMLDecodeError):
        return False
    return True


def _changed(root: Path, core: Path, commit: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="resana-core-") as staging:
        exported = Path(staging)
        _export(core, commit, exported)
        theirs, ours = set(_files(exported)), set(_files(root))
        lines = [f"+ {p}" for p in sorted(ours - theirs)]
        lines += [f"- {p}" for p in sorted(theirs - ours)]
        lines += [
            f"~ {p}" for p in sorted(ours & theirs) if _content(root / p) != _content(exported / p)
        ]
    return lines


def check(root: Path, core: Path | None = None) -> str:
    root = root.resolve()
    try:
        recorded = json.loads((root / VENDOR_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise VendorError(
            f"{root / VENDOR_FILE} is missing; vendor Core with scripts/vendor.py"
        ) from exc
    digest, count = tree_hash(root)
    version = _version(root)
    if recorded.get("sha256") == digest and recorded.get("version") == version:
        return f"{PACKAGE} {version} ({str(recorded.get('commit'))[:12]}) ✓ {digest[:12]}, {count} files"
    lines = [
        f"{root} drifted from the vendored {PACKAGE} {recorded.get('version')} "
        f"at {str(recorded.get('commit'))[:12]} ({str(recorded.get('sha256'))[:12]} ≠ {digest[:12]}).",
        "Change Core in the Core repository and re-vendor it with scripts/vendor.py.",
    ]
    if core is not None and recorded.get("commit"):
        lines += _changed(root, core.resolve(), str(recorded["commit"]))
    raise VendorError("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "product", nargs="?", type=Path, help="product repository (vendors into platform/core)"
    )
    parser.add_argument(
        "--dest", type=Path, help="exact destination instead of <product>/platform/core"
    )
    parser.add_argument(
        "--ref", default="HEAD", help="Core commit, tag or branch to export (default HEAD)"
    )
    parser.add_argument(
        "--core", type=Path, help="Core checkout (default: the one this script is in)"
    )
    parser.add_argument(
        "--check", action="store_true", help="verify a vendored copy against VENDOR.json"
    )
    parser.add_argument(
        "--root", type=Path, help="vendored copy to check (default: this script's tree)"
    )
    parser.add_argument(
        "--force", action="store_true", help="replace a destination that is not Core"
    )
    args = parser.parse_args(argv)
    here = Path(__file__).resolve().parents[1]
    dest = args.dest or (args.product / DEFAULT_PLACE if args.product else None)
    try:
        if args.check:
            lines = [check(args.root or dest or here, args.core)]
        elif dest is None:
            parser.error("name the product repository or --dest")
        else:
            record = vendor(args.core or here, dest, args.ref, force=args.force)
            lines = [
                f"{record['package']} {record['version']} ({str(record['commit'])[:12]}) → {dest}",
                f"{VENDOR_FILE}: sha256 {record['sha256']}, {record['files']} files",
            ]
    except VendorError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
