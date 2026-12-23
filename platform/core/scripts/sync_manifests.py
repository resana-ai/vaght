#!/usr/bin/env python3
"""Copy products' own manifests into Core's ``deploy/products/``, and check the copies for drift.

A product's own repository is authoritative for its manifest (``deploy/resana/product.yaml``).
Core's copies under ``deploy/products/`` exist for development, the compose stack and Core's tests
only. Each copy is the product's file byte for byte, taken from a commit (``PATH@REV``) or from the
checkout's working tree (``PATH``), and saved as ``deploy/products/<id>.yaml``.

    # copy Moaref's manifest as committed at 31a2960 and Fori's from its working tree
    uv run python scripts/sync_manifests.py ../moaref@31a2960 ../fori

    # fail when a copy differs from the product's file, or a manifest is invalid
    uv run python scripts/sync_manifests.py --check ../moaref@31a2960 ../fori

    # with no checkouts: validate every copy in deploy/products/ and nothing else
    uv run python scripts/sync_manifests.py --check

Every manifest is validated against Core's manifest schema (unknown ``core.`` scopes included) with
each ``${VAR:-default}`` at its default, and checked for Core scopes no call can use
(:func:`resana_core.registry.over_grants`). Which routes a product calls only the product knows:
its own tests check that each listed scope is needed (Fori's tests/unit/test_core_scopes.py).
"""

from __future__ import annotations

import argparse
import difflib
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from resana_core import registry

ROOT = Path(__file__).resolve().parents[1]
COPIES = ROOT / "deploy" / "products"
IN_PRODUCT = Path("deploy") / "resana" / "product.yaml"


@dataclass
class Source:
    checkout: Path
    rev: str | None

    @classmethod
    def parse(cls, arg: str) -> Source:
        path, sep, rev = arg.rpartition("@")
        if sep and path and "/" not in rev:
            return cls(Path(path), rev)
        return cls(Path(arg), None)

    def __str__(self) -> str:
        where = self.checkout / IN_PRODUCT
        return f"{where}@{self.rev}" if self.rev else str(where)

    def read(self) -> bytes:
        if self.rev is None:
            return (self.checkout / IN_PRODUCT).read_bytes()
        shown = subprocess.run(
            ["git", "-C", str(self.checkout), "show", f"{self.rev}:{IN_PRODUCT.as_posix()}"],
            capture_output=True,
            check=False,
        )
        if shown.returncode != 0:
            raise SystemExit(f"{self}: {shown.stderr.decode().strip()}")
        return shown.stdout


def validate(text: bytes, where: str) -> registry.ProductManifest:
    """The manifest in ``text``, valid against Core's schema, else exit naming what is wrong."""
    try:
        data = yaml.safe_load(registry.expand(text.decode("utf-8"), env={}))
    except (registry.ManifestError, yaml.YAMLError, UnicodeDecodeError) as exc:
        raise SystemExit(f"{where}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"{where}: the file must contain a mapping")
    try:
        return registry.parse_manifest(data)
    except registry.ManifestError as exc:
        raise SystemExit(f"{where}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("checkouts", nargs="*", help="product checkouts, as PATH or PATH@REV")
    parser.add_argument("--check", action="store_true", help="fail on drift; change nothing")
    parser.add_argument("--dest", type=Path, default=COPIES, help="where Core's copies live")
    args = parser.parse_args(argv)

    failed = False
    for source in (Source.parse(a) for a in args.checkouts):
        text = source.read()
        manifest = validate(text, str(source))
        copy = args.dest / f"{manifest.id}.yaml"
        current = copy.read_bytes() if copy.exists() else b""
        if current == text:
            print(f"{manifest.id}: {copy.relative_to(args.dest.parent.parent)} matches {source}")
            continue
        if args.check:
            failed = True
            print(f"{manifest.id}: {copy} differs from {source}", file=sys.stderr)
            sys.stderr.writelines(
                difflib.unified_diff(
                    current.decode("utf-8", "replace").splitlines(keepends=True),
                    text.decode("utf-8").splitlines(keepends=True),
                    fromfile=str(copy),
                    tofile=str(source),
                )
            )
            continue
        copy.write_bytes(text)
        print(f"{manifest.id}: copied {source} to {copy}")

    try:
        manifests = registry.load_dir(args.dest, env={})
    except registry.ManifestError as exc:
        print(f"{args.dest}: {exc}", file=sys.stderr)
        return 1
    for manifest in manifests:
        for problem in registry.over_grants(manifest):
            failed = True
            print(f"over-grant: {problem}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
