"""Copy the stack's configuration into the Helm chart (charts can only read their own files).

Run after editing config/: python3 scripts/sync_helm_files.py
It also packs the Keycloak login theme as a provider JAR, so one ConfigMap key carries it.
"""

import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "helm" / "resana-hire" / "files"
FILES.mkdir(parents=True, exist_ok=True)
for src, dst in {
    "config/litellm/config.yaml": "litellm.yaml",
    "config/keycloak/realm-resana.json": "realm-resana.json",
    "config/redpanda/topics.txt": "topics.txt",
    "config/postgres/init.sh": "postgres-init.sh",
}.items():
    shutil.copyfile(ROOT / src, FILES / dst)

theme = ROOT / "config" / "keycloak" / "themes"
jar = FILES / "resana-keycloak-theme.jar"
with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr(
        "META-INF/keycloak-themes.json",
        json.dumps({"themes": [{"name": "resana", "types": ["login"]}]}),
    )
    for path in sorted(theme.rglob("*")):
        if path.is_file():
            info = zipfile.ZipInfo(
                f"theme/{path.relative_to(theme).as_posix()}", (2026, 1, 1, 0, 0, 0)
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
count = len(list(FILES.iterdir()))
print(f"synced {count} files into {FILES.relative_to(ROOT)} ({jar.stat().st_size} byte theme)")
