"""Published login defaults must survive both one-line and wrapped Zod declarations."""

import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def test_config_includes_each_web_setting_and_exact_scope_default():
    render = runpy.run_path(str(ROOT / "scripts/config_table.py"))["document"]
    article = render()
    entries = [s for s in article.splitlines() if s.startswith("| `OIDC_SCOPES` |")]
    apps = ("web",)
    assert len(entries) == len(apps)
    for app, row in zip(apps, entries, strict=True):
        source = (ROOT / "apps" / app / "src/lib/env.ts").read_text()
        for name in re.findall(r"^  ([A-Z][A-Z_0-9]+): z", source, re.MULTILINE):
            assert f"| `{name}` |" in article
        match = re.search(r'OIDC_SCOPES: z\s*\.string\(\)\s*\.default\(\s*"([^"]+)"', source)
        assert match is not None
        assert match[1] in row
        assert ("core.approvals:write" in row) == (app == "web")
