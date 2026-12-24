"""Documents and the worker role, ported from Kadr's platform tests. Résumés a product sends are
read: a PDF with a text layer, an RTF in Persian, and, with Tesseract, a photo and a scanned PDF
(OCR). The worker process starts, reports ready with the product topics it consumes, serves its
probes and metrics, and stops cleanly on SIGTERM."""

import asyncio
import contextlib
import io
import os
import secrets
import shutil
import signal
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from harness import free_port
from PIL import Image, ImageDraw, ImageFont
from stack import Stack, User

LINES = [
    "Arash Noori",
    "Backend developer, Python and Go",
    "arash.noori@example.com",
    "Phone 0912 333 4455",
]
RTF = (
    b"{\\rtf1\\ansi\\ansicpg1256\\uc1{\\fonttbl{\\f0 Tahoma;}}\\pard "
    b"\\u1606?\\u1740?\\u1605?\\u1575? \\u1585?\\u1590?\\u1608?\\u1740?\\par "
    b"nima.rtf@example.com\\par 0912 444 5566\\par Python, PostgreSQL, Kubernetes}"
)
RESUME_HTML = """<html><body>
<h1>Fixture Person</h1>
<p>Senior backend developer in Tehran. fixture.person@example.com, 0912 777 8800.</p>
<h2>Experience</h2>
<p>Six years building payment services with Python, FastAPI and PostgreSQL, including the
ledger, settlement jobs and the public API that small shops use every day.</p>
<p>Led the move of batch jobs to Kubernetes and cut nightly run time from four hours to forty
minutes, with tracing and alerts the on-call team relies on.</p>
<h2>Education</h2><p>BSc in Computer Engineering, Amirkabir University of Technology.</p>
</body></html>"""


def scanned(fmt: str) -> bytes:
    image = Image.new("RGB", (1400, 500), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=44)
    for i, line in enumerate(LINES):
        draw.text((60, 50 + i * 100), line, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


async def read(intake: User, name: str, data: bytes, kind: str) -> dict[str, Any]:
    res = await intake.post(
        "/platform/v1/documents/parse",
        files={"file": (name, data, kind)},
        data={"kind": "resume", "retain": "false"},
    )
    assert res.status_code == 200, res.text
    return dict(res.json())


async def test_pdf_and_rtf_resumes_are_read(stack: Stack) -> None:
    kadr = await stack.as_service("kadr", stack.org)
    rendered = await kadr.post(
        "/platform/v1/documents/render",
        json={"html": RESUME_HTML, "format": "pdf", "file_name": "cv.pdf"},
        headers={"Idempotency-Key": secrets.token_hex(8)},
    )
    assert rendered.status_code == 200, rendered.text
    assert rendered.content.startswith(b"%PDF-")

    intake = await stack.as_service("kadr-intake", stack.org)
    pdf = await read(intake, "cv.pdf", rendered.content, "application/pdf")
    assert pdf["status"] == "parsed"
    assert pdf["method"] == "text"
    assert sum(len(p) for p in pdf["pages"]) > 200
    assert pdf["fields"]["email"]["value"] == "fixture.person@example.com"
    assert pdf["language"] == "en"

    rich = await read(intake, "nima.rtf", RTF, "text/rtf")
    assert rich["status"] == "parsed"
    assert "نیما رضوی" in rich["pages"][0]
    assert "nima.rtf@example.com" in rich["pages"][0]
    assert rich["fields"]["email"]["value"] == "nima.rtf@example.com"

    res = await intake.post(
        "/platform/v1/documents/parse",
        files={"file": ("virus.exe", b"MZ" + b"\x00" * 64, "application/x-msdownload")},
    )
    assert res.status_code == 415


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs the tesseract OCR engine")
async def test_scanned_and_photographed_resumes_are_read(stack: Stack) -> None:
    intake = await stack.as_service("kadr-intake", stack.org)
    for name, data, kind in (
        ("arash.png", scanned("PNG"), "image/png"),
        ("scan.pdf", scanned("PDF"), "application/pdf"),
    ):
        parsed = await read(intake, name, data, kind)
        assert parsed["status"] == "parsed", (name, parsed)
        assert parsed["method"] == "ocr"
        joined = " ".join(parsed["pages"])
        assert "arash.noori@example.com" in joined
        assert "Backend developer" in joined
        assert parsed["fields"]["email"]["value"] == "arash.noori@example.com"


async def test_worker_starts_serves_health_and_stops(
    stack: Stack, core_env: dict[str, str], tmp_path: Path
) -> None:
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("CORE_")}
    env.pop("OPENROUTER_API_KEY", None)  # the worker never calls a model here
    env.update(core_env)
    with (tmp_path / "worker.log").open("wb") as out:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "resana_core",
            "worker",
            "--port",
            str(port),
            "--no-inbound-smtp",
            env=env,
            stdout=out,
            stderr=out,
        )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            async with asyncio.timeout(60):
                while True:
                    with contextlib.suppress(httpx.HTTPError):
                        ready = await http.get("/readyz")
                        if ready.status_code == 200:
                            break
                    assert process.returncode is None, (tmp_path / "worker.log").read_text()
                    await asyncio.sleep(0.2)
            info = ready.json()
            assert info["status"] == "ok"
            assert "kadr.application" in info["topics"]
            assert info["inbound_smtp"] is False
            assert (await http.get("/livez")).json() == {"status": "ok"}
            metrics = await http.get("/metrics")
            assert metrics.status_code == 200
            assert "core_" in metrics.text
        process.send_signal(signal.SIGTERM)
        async with asyncio.timeout(30):
            code = await process.wait()
        assert code == 0, (tmp_path / "worker.log").read_text()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
