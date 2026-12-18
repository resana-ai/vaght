#!/usr/bin/env bash
# Check both the working Core tree and its original release after reversing the recorded patch.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 platform/core/scripts/vendor.py --check
python3 - <<'PY'
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

root = Path("platform/core")
patch = Path("platform/core-local.patch").resolve()
meta = json.loads((root / "VENDOR.json").read_text())
check = runpy.run_path(str(root / "scripts/vendor.py"))
if "local_patch" not in meta and not patch.exists():
    # A future unmodified upstream release uses the standard vendor check.
    raise SystemExit(0)
if meta["local_patch"]["sha256"] != hashlib.sha256(patch.read_bytes()).hexdigest():
    raise SystemExit("The recorded Core patch changed.")
if meta["files"] != check["tree_hash"](root)[1]:
    raise SystemExit("Unexpected file count in patched Core.")
with tempfile.TemporaryDirectory() as tmp:
    target = Path(tmp) / root
    shutil.copytree(root, target, symlinks=True, ignore=shutil.ignore_patterns(*check["SKIP"]))
    subprocess.run(["git", "apply", "--reverse", str(patch)], check=True, cwd=tmp)
    before = meta["upstream"]
    if check["tree_hash"](target) != (before["sha256"], before["files"]):
        raise SystemExit("The Core patch no longer restores the original vendored release.")
    subprocess.run(["git", "apply", str(patch)], check=True, cwd=tmp)
    if check["tree_hash"](target) != (meta["sha256"], meta["files"]):
        raise SystemExit("The Core patch no longer produces the checked-in tree.")
print(f"Checked the recorded patch against upstream {meta['commit'][:12]}.")
PY
