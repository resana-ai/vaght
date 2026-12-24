"""The Copilot page's strings: every key in English has a Persian one, and every key its script
asks for exists."""

import re
from pathlib import Path

from resana_core.web.routes_copilot import messages

SCRIPT = Path(__file__).parents[2] / "src" / "resana_core" / "web" / "static" / "copilot.js"


def test_persian_has_every_english_key() -> None:
    assert set(messages("fa")) == set(messages("en"))


def test_every_key_the_script_uses_exists() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    plain = set(re.findall(r'\bt\("([a-z_.]+)"', text))
    families = set(re.findall(r"\bt\(`([a-z_]+)\.\$\{", text))
    known = set(messages("en"))
    assert plain, "the script asks for no strings"
    assert plain <= known, plain - known
    for family in families:
        assert any(key.startswith(f"{family}.") for key in known), family
