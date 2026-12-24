import asyncio
import codecs
import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import structlog
from docx import Document
from jinja2 import TemplateError
from jinja2.sandbox import SandboxedEnvironment
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.errors import ProblemError
from resana_core.kit.text import normalize_email, normalize_phone, to_ascii_digits
from resana_core.models import Product, StoredFile
from resana_core.runtime import Runtime
from resana_core.services import ai, files
from resana_core.templating import web_env

log = structlog.get_logger(__name__)

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?:\+98|0098|0)?9\d{2}[\s-]?\d{3}[\s-]?\d{4}")
LINK = re.compile(
    r"https?://[^\s)>\]]+|(?:www\.)?(?:linkedin\.com|github\.com|gitlab\.com)/[^\s)>\]]+",
    re.IGNORECASE,
)
PERSIAN = re.compile(r"[؀-ۿ]")
FONTS = Path(__file__).resolve().parent.parent / "web" / "static" / "fonts"
RESUME_PROMPT = "prompts/core/resume_fields"
MIN_TEXT = 40


def _pdf_text(data: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "").strip() for page in reader.pages[:30]]


def _docx_text(data: bytes) -> list[str]:
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(dict.fromkeys(cells)))
    return ["\n".join(parts)]


RTF_TOKEN = re.compile(
    r"\\([a-z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-f]{2})|\\([^a-z])|([{}])|[\r\n]+|(.)",
    re.IGNORECASE | re.DOTALL,
)
RTF_SKIPPED = frozenset(
    {
        "colortbl",
        "datastore",
        "filetbl",
        "fonttbl",
        "footer",
        "footerf",
        "footerl",
        "footerr",
        "generator",
        "header",
        "headerf",
        "headerl",
        "headerr",
        "info",
        "latentstyles",
        "listoverridetable",
        "listtable",
        "object",
        "pict",
        "revtbl",
        "rsidtbl",
        "stylesheet",
        "themedata",
        "xmlnstbl",
    }
)
RTF_TEXT = {
    "par": "\n",
    "line": "\n",
    "sect": "\n\n",
    "page": "\n\n",
    "tab": "\t",
    "emdash": "\u2014",
    "endash": "\u2013",
    "bullet": "\u2022",
    "lquote": "\u2018",
    "rquote": "\u2019",
    "ldblquote": "\u201c",
    "rdblquote": "\u201d",
}


def _codec(name: str) -> str:
    try:
        return codecs.lookup(name).name
    except LookupError:
        return "cp1252"


def _rtf_text(data: bytes) -> list[str]:
    out: list[str] = []
    groups: list[tuple[int, bool]] = []
    ignorable, unicode_skip, skip, codepage = False, 1, 0, "cp1252"
    for match in RTF_TOKEN.finditer(data.decode("latin-1")):
        word, arg, hexcode, symbol, brace, char = match.groups()
        if brace:
            skip = 0
            if brace == "{":
                groups.append((unicode_skip, ignorable))
            elif groups:
                unicode_skip, ignorable = groups.pop()
        elif symbol:
            skip = 0
            if symbol == "*":
                ignorable = True
            elif not ignorable and symbol in "{}\\~":
                out.append("\xa0" if symbol == "~" else symbol)
        elif word:
            skip = 0
            name = word.lower()
            if name in RTF_SKIPPED:
                ignorable = True
            elif name == "ansicpg" and arg:
                codepage = _codec(f"cp{arg}")
            elif ignorable:
                continue
            elif name in RTF_TEXT:
                out.append(RTF_TEXT[name])
            elif name == "uc" and arg:
                unicode_skip = int(arg)
            elif name == "u" and arg:
                out.append(chr(int(arg) % 65536))
                skip = unicode_skip
        elif hexcode or char:
            if skip:
                skip -= 1
            elif not ignorable:
                out.append(
                    bytes([int(hexcode, 16)]).decode(codepage, "replace") if hexcode else char
                )
    return ["".join(out).strip()]


def _ocr_images(images: list[bytes], command: str, languages: str) -> list[str]:
    out: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for index, image in enumerate(images):
            source = Path(tmp) / f"page-{index}.png"
            source.write_bytes(image)
            result = subprocess.run(
                [command, str(source), "stdout", "-l", languages, "--psm", "4"],
                capture_output=True,
                timeout=120,
                check=False,
            )
            out.append(result.stdout.decode("utf-8", errors="replace").strip())
    return out


def _pdf_images(data: bytes, limit: int = 8) -> list[bytes]:
    import pypdfium2

    pdf = pypdfium2.PdfDocument(data)
    images: list[bytes] = []
    try:
        for index in range(min(len(pdf), limit)):
            bitmap = pdf[index].render(scale=2.5).to_pil()
            buffer = io.BytesIO()
            bitmap.save(buffer, format="PNG")
            images.append(buffer.getvalue())
    finally:
        pdf.close()
    return images


def ocr_available(rt: Runtime) -> bool:
    return bool(rt.settings.ocr_command and shutil.which(rt.settings.ocr_command))


def extract_pages(
    rt: Runtime, data: bytes, content_type: str, source_encoding: str | None = None
) -> tuple[list[str], str]:
    """The text of each page, and how it was read. Text files are read in the encoding they
    arrived in (``source_encoding``: UTF-8, UTF-16 or Windows-1256)."""
    method = "text"
    if content_type == "application/pdf":
        pages = _pdf_text(data)
        if sum(len(p) for p in pages) < MIN_TEXT and ocr_available(rt):
            pages = _ocr_images(
                _pdf_images(data), str(rt.settings.ocr_command), rt.settings.ocr_languages
            )
            method = "ocr"
        return pages, method
    if content_type == files.DOCX:
        return _docx_text(data), method
    if content_type in ("application/rtf", "text/rtf"):
        return _rtf_text(data), method
    if content_type.startswith("image/"):
        if not ocr_available(rt):
            return [], "unsupported"
        return _ocr_images([data], str(rt.settings.ocr_command), rt.settings.ocr_languages), "ocr"
    if content_type.startswith("text/"):
        return [files.text_in(data, source_encoding, content_type)], method
    return [], "unsupported"


def contact_fields(pages: list[str]) -> dict[str, dict[str, Any]]:
    text = to_ascii_digits("\n".join(pages))
    out: dict[str, dict[str, Any]] = {}
    emails = [e for e in (normalize_email(m.group(0)) for m in EMAIL.finditer(text)) if e]
    if emails:
        out["email"] = {"value": emails[0], "confidence": 0.98, "source": "pattern"}
    phones = [p for p in (normalize_phone(m.group(0)) for m in PHONE.finditer(text)) if p]
    if phones:
        out["phone"] = {"value": phones[0], "confidence": 0.95, "source": "pattern"}
    links = sorted({m.group(0).rstrip(".,;") for m in LINK.finditer(text)})
    if links:
        out["links"] = {"value": links, "confidence": 0.97, "source": "pattern"}
    return out


def language_of(pages: list[str]) -> str | None:
    text = "".join(pages)
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    return "fa" if len(PERSIAN.findall(text)) / len(letters) > 0.3 else "en"


async def structured_fields(
    session: AsyncSession,
    rt: Runtime,
    pages: list[str],
    *,
    org_id: str | None,
    product: str,
    locale: str,
) -> dict[str, dict[str, Any]]:
    if not rt.llm.configured:
        return {}
    text = "\n\n".join(f"[page {i}]\n{p[:6000]}" for i, p in enumerate(pages, start=1))[:16000]
    try:
        result = await ai.run_prompt(
            rt,
            prompt_id=RESUME_PROMPT,
            payload={"text": text},
            product="core",
            org_id=None,
            locale=locale,
        )
    except ProblemError as exc:
        log.info("documents.fields_unavailable", reason=exc.code, product=product, org_id=org_id)
        return {}
    output = result["output"]
    fields: dict[str, dict[str, Any]] = {}
    for key in ("name", "headline", "city", "years_experience", "skills", "education", "languages"):
        item = output.get(key)
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        if value in (None, "", []):
            continue
        fields[key] = {
            "value": value,
            "confidence": float(item.get("confidence") or 0.5),
            "source": "ai",
            "model_version": result["model_version"],
        }
    return fields


async def parse(
    session: AsyncSession,
    rt: Runtime,
    stored: StoredFile,
    *,
    product: str,
    locale: str = "en",
    kind: str = "resume",
) -> dict[str, Any]:
    if stored.scan_status in ("queued", "awaiting_upload"):
        raise ProblemError(409, "scan_pending", "the file is still being scanned")
    data = await files.read(rt, stored)
    try:
        pages, method = await asyncio.to_thread(
            extract_pages, rt, data, stored.content_type, stored.source_encoding
        )
    except Exception as exc:
        log.warning("documents.extract_failed", file_id=stored.id, error=str(exc)[:200])
        pages, method = [], "failed"
    pages = [re.sub(r"[ \t]+", " ", p).strip() for p in pages]
    if not "".join(pages).strip():
        await outbox.emit(
            session,
            "core.document.parsed",
            key=stored.id,
            org_id=stored.org_id,
            data={"file_id": stored.id, "status": "failed", "product": product},
        )
        return {
            "document_id": stored.id,
            "file_id": stored.id,
            "kind": kind,
            "status": "failed",
            "pages": [],
            "text": "",
            "fields": {},
            "language": None,
            "method": method,
        }
    fields = contact_fields(pages)
    fields.update(
        await structured_fields(
            session, rt, pages, org_id=stored.org_id, product=product, locale=locale
        )
    )
    await outbox.emit(
        session,
        "core.document.parsed",
        key=stored.id,
        org_id=stored.org_id,
        data={"file_id": stored.id, "status": "parsed", "product": product, "method": method},
    )
    return {
        "document_id": stored.id,
        "file_id": stored.id,
        "kind": kind,
        "status": "parsed",
        "pages": pages,
        "text": "\n\n".join(pages),
        "fields": fields,
        "language": language_of(pages),
        "method": method,
    }


BASE_CSS = """
@page { size: A4; margin: 22mm 18mm; @bottom-center { content: counter(page) " / " counter(pages); font-size: 9pt; color: #8A8FA3; } }
@font-face { font-family: Vazirmatn; src: url('%(fa)s') format('woff2'); }
@font-face { font-family: Sora; src: url('%(en)s') format('woff2'); }
html { font-family: Vazirmatn, Sora, sans-serif; font-size: 11pt; color: #0B1020; line-height: 1.85; }
h1, h2, h3 { line-height: 1.4; }
table { border-collapse: collapse; width: 100%%; }
td, th { border: 1px solid #E7E2D8; padding: 6pt 8pt; text-align: start; }
"""


def _local_fetcher() -> Any:
    from weasyprint.urls import URLFetcher

    class LocalOnly(URLFetcher):  # type: ignore[misc]
        """Product HTML may only use inline data and Core's own fonts: no network fetches."""

        def fetch(self, url: str, headers: dict[str, str] | None = None) -> Any:
            if url.startswith("data:") or url.startswith(FONTS.as_uri()):
                return super().fetch(url, headers)
            raise ValueError(f"{url[:60]} is not loaded: documents render offline")

    return LocalOnly(allowed_protocols=("data", "file"))


def _render_pdf(html: str) -> bytes:
    from weasyprint import CSS, HTML

    fetcher = _local_fetcher()
    css = CSS(
        string=BASE_CSS
        % {
            "fa": (FONTS / "Vazirmatn-Arabic.woff2").as_uri(),
            "en": (FONTS / "Sora-Latin.woff2").as_uri(),
        },
        url_fetcher=fetcher,
    )
    return bytes(
        HTML(string=html, base_url=str(FONTS), url_fetcher=fetcher).write_pdf(stylesheets=[css])
    )


async def render_pdf(html: str) -> bytes:
    if not html.strip():
        raise ProblemError(422, "validation_error", "html is required")
    return await asyncio.to_thread(_render_pdf, html)


_doc_env = SandboxedEnvironment(autoescape=True)


async def html_for(
    session: AsyncSession,
    *,
    product: str,
    html: str | None,
    template: str | None,
    data: dict[str, Any],
    title: str | None,
    locale: str,
) -> tuple[str, str]:
    """The HTML to render and its title: the caller's own ``html``, the product's manifest
    template (``documents:``), or Core's generic layout of ``data`` when none is declared."""
    if html:
        return html, (title or "document")
    if not template:
        raise ProblemError(422, "validation_error", "send html or a template")
    meta = await session.get(Product, product)
    declared: dict[str, Any] = dict((meta.manifest or {}).get("documents") or {}) if meta else {}
    spec = declared.get(template) or declared.get(template.removeprefix(f"{product}."))
    rtl = locale == "fa"
    if spec:
        names = spec.get("title") or {}
        heading = str(
            title or names.get(locale) or names.get("en") or data.get("title") or template
        )
        try:
            body = _doc_env.from_string(str(spec["html"])).render(
                **data, locale=locale, rtl=rtl, title=heading
            )
        except TemplateError as exc:
            raise ProblemError(
                422, "template_error", f"{template} could not be rendered: {exc}"
            ) from exc
        return body, heading
    heading = str(title or data.get("title") or template)
    body = web_env.get_template("documents/generic.html").render(
        title=heading,
        rtl=rtl,
        sections=_sections(data),
    )
    return body, heading


def _sections(data: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key, value in data.items():
        if key == "title" or value in (None, "", [], {}):
            continue
        label = str(key).replace("_", " ").strip().capitalize()
        if isinstance(value, dict):
            out.append({"label": label, "rows": [(str(k), str(v)) for k, v in value.items()]})
        elif isinstance(value, list):
            rows = [
                " · ".join(f"{v}" for v in item.values()) if isinstance(item, dict) else str(item)
                for item in value
            ]
            out.append({"label": label, "items": rows})
        else:
            out.append({"label": label, "text": str(value)})
    return out


async def render(
    session: AsyncSession, rt: Runtime, *, html: str, title: str, org_id: str | None, product: str
) -> dict[str, Any]:
    if not html.strip():
        raise ProblemError(422, "validation_error", "html is required")
    pdf = await asyncio.to_thread(_render_pdf, html)
    safe = re.sub(r"[^\w؀-ۿ -]+", "", title).strip()[:80] or "document"
    stored = await files.store_bytes(
        session,
        rt,
        org_id=org_id,
        product=product,
        name=f"{safe}.pdf",
        content_type="application/pdf",
        data=pdf,
    )
    await outbox.emit(
        session,
        "core.document.rendered",
        key=stored.id,
        org_id=org_id,
        data={"file_id": stored.id, "product": product},
    )
    return {
        "document_id": stored.id,
        "file_id": stored.id,
        "url": files.signed_url(rt, stored.id, 3600),
        "sha256": stored.sha256,
        "content_type": "application/pdf",
        "size": stored.size,
    }
