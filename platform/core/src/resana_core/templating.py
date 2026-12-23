import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from resana_core.i18n import Translator

_ROOT = Path(__file__).parent

web_env = Environment(
    loader=FileSystemLoader(_ROOT / "web" / "templates"),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
    enable_async=False,
)


def _avatar_class(user_id: str | None) -> str:
    if not user_id:
        return "av-x"
    return f"av-{int(hashlib.sha256(user_id.encode()).hexdigest(), 16) % 8}"


def _initial(name: str | None) -> str:
    cleaned = (name or "").strip()
    return cleaned[:1].upper() if cleaned else "?"


web_env.globals["avatar_class"] = _avatar_class
web_env.filters["initial"] = _initial
web_env.filters["fromiso"] = datetime.fromisoformat

email_env = Environment(
    loader=FileSystemLoader(_ROOT / "emails"),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


@dataclass(slots=True)
class EmailContent:
    subject: str
    heading: str
    paragraphs: list[str] = field(default_factory=list)
    code: str | None = None
    button: tuple[str, str] | None = None
    footnote: str | None = None
    org_name: str | None = None
    preformatted: str | None = None


def render_email(content: EmailContent, t: Translator, *, brand: str) -> tuple[str, str]:
    context: dict[str, Any] = {
        "c": content,
        "t": t,
        "dir": t.dir,
        "lang": t.locale,
        "brand": brand,
    }
    html = email_env.get_template("layout.html").render(**context)
    lines = [content.heading, ""]
    if content.preformatted:
        lines += [content.preformatted, ""]
    lines += [*content.paragraphs]
    if content.code:
        lines += ["", t.num(content.code) if t.locale == "fa" else content.code, ""]
    if content.button:
        lines += ["", f"{content.button[0]}: {content.button[1]}"]
    if content.footnote:
        lines += ["", content.footnote]
    lines += ["", "—", brand]
    return "\n".join(lines).strip() + "\n", html
