"""File uploads over the Platform API, ported from Kadr's platform tests: Core refuses types it
does not accept, sniffs the real type from the bytes, signs single-use upload links that expire,
and keeps one org's files from another."""

import codecs
import csv
import hashlib
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import update
from stack import Stack, User

from resana_core.models import StoredFile

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32


async def ticket(http: User, name: str, content_type: str, size: int) -> dict[str, str]:
    res = await http.post(
        "/platform/v1/files", json={"name": name, "content_type": content_type, "size": size}
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


async def test_uploads_are_sniffed_signed_and_single_use(stack: Stack) -> None:
    http = await stack.as_service("kadr", stack.org)
    async with httpx.AsyncClient(timeout=60) as raw:
        res = await http.post(
            "/platform/v1/files",
            json={"name": "tool.exe", "content_type": "application/x-msdownload", "size": 10},
        )
        assert res.status_code == 415
        res = await http.post(
            "/platform/v1/files",
            json={"name": "big.pdf", "content_type": "application/pdf", "size": 0},
        )
        assert res.status_code == 413

        photo = await ticket(http, "scan.pdf", "application/pdf", len(JPEG))
        tampered = photo["upload_url"].replace("sig=", "sig=x")
        assert (await raw.put(tampered, content=JPEG)).status_code == 403
        assert (await raw.put(photo["upload_url"], content=b"")).status_code in (400, 422)
        assert (await raw.put(photo["upload_url"], content=JPEG)).status_code == 204
        assert (await raw.put(photo["upload_url"], content=JPEG)).status_code == 409
        info = (await http.get(f"/platform/v1/files/{photo['file_id']}")).json()
        assert info["content_type"] == "image/jpeg"
        link = (
            await http.get(f"/platform/v1/files/{photo['file_id']}/url", params={"ttl": 60})
        ).json()["url"]
        res = await raw.get(link)
        assert res.status_code == 200
        assert res.headers["content-disposition"].startswith("inline")
        assert res.content == JPEG

        sticker = await ticket(http, "sticker.webp", "image/webp", len(WEBP))
        assert (await raw.put(sticker["upload_url"], content=WEBP)).status_code == 204
        sniffed = await http.get(f"/platform/v1/files/{sticker['file_id']}")
        assert sniffed.json()["content_type"] == "image/webp"

        junk = await ticket(http, "junk.pdf", "application/pdf", 64)
        res = await raw.put(junk["upload_url"], content=b"\x00\x01\x02binary" * 4)
        assert res.status_code == 415

        pending = await ticket(http, "later.pdf", "application/pdf", 64)
        link = (await http.get(f"/platform/v1/files/{pending['file_id']}/url")).json()["url"]
        assert (await raw.get(link)).status_code == 409
        # the upload window closes: move its end into the past, as time would
        async with stack.core.rt.sessionmaker() as session, session.begin():
            await session.execute(
                update(StoredFile)
                .where(StoredFile.id == pending["file_id"])
                .values(upload_expires_at=datetime.now(UTC) - timedelta(minutes=1))
            )
        res = await raw.put(pending["upload_url"], content=b"%PDF-1.4 late")
        assert res.status_code == 410

        outsider = await stack.as_platform_user("parisa", org=stack.other_org)
        res = await outsider.get(f"/platform/v1/files/{photo['file_id']}")
        assert res.status_code in (403, 404)

        assert (await http.delete(f"/platform/v1/files/{photo['file_id']}")).status_code == 204
        assert (await http.get(f"/platform/v1/files/{photo['file_id']}")).status_code == 404
        assert (await http.get("/platform/v1/files/file_missing")).status_code == 404


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


# Moaref's payroll export as Excel opens it: UTF-8 with a byte-order mark, CRLF line ends
PAYROLL_UTF8_BOM = (
    codecs.BOM_UTF8
    + (
        "کد پرسنلی,نام,نام خانوادگی,حقوق پایه,خالص پرداختی\r\n"
        "1001,علی,رضایی,185000000,162350000\r\n"
        "1002,زهرا,کریمی,210000000,184900000\r\n"
    ).encode()
)


async def test_text_files_download_byte_for_byte_and_read_as_persian(stack: Stack) -> None:
    """Core never changes the bytes it stores. A payroll export in UTF-8 with a byte-order mark
    (for Excel), a member list in Windows-1256 (Excel's CSV on Persian Windows, and what legacy
    payroll software reads) and one in UTF-16 ("Unicode Text") each download through a signed
    URL with the SHA-256 they were uploaded with. Readers still get Persian text: the UTF-8 view
    (``/files/{id}/text``) and ``/documents/parse`` decode each in its recorded encoding."""
    http = await stack.as_service("kadr", stack.org)
    cases = [
        ("payroll.csv", "text/csv", PAYROLL_UTF8_BOM, "utf-8-sig", "utf-8", ",", "علی"),
        (
            "members.csv",
            "text/csv",
            (FIXTURES / "members-excel-cp1256.csv").read_bytes(),
            "windows-1256",
            "windows-1256",
            ",",
            "علي",  # code page 1256 has the Arabic yeh only
        ),
        (
            "members.txt",
            "text/plain",
            (FIXTURES / "members-excel-unicode.txt").read_bytes(),
            "utf-16le",
            "utf-16",
            "\t",
            "علی",
        ),
    ]
    async with httpx.AsyncClient(timeout=60) as raw:
        for name, kind, original, encoding, charset, separator, first_name in cases:
            digest = hashlib.sha256(original).hexdigest()
            upload = await ticket(http, name, kind, len(original))
            assert (await raw.put(upload["upload_url"], content=original)).status_code == 204
            file_id = upload["file_id"]
            info = (await http.get(f"/platform/v1/files/{file_id}")).json()
            assert info["content_type"] == kind
            assert info["source_encoding"] == encoding, name
            assert info["size"] == len(original)
            assert info["sha256"] == digest

            link = (await http.get(f"/platform/v1/files/{file_id}/url")).json()["url"]
            downloaded = await raw.get(link)
            assert downloaded.status_code == 200, downloaded.text
            assert hashlib.sha256(downloaded.content).hexdigest() == digest, name
            assert downloaded.headers["content-type"] == f"{kind}; charset={charset}"
            bearer = await http.get(f"/platform/v1/files/{file_id}/content")
            assert bearer.content == original

            # the reader's view: UTF-8 without a byte-order mark, rows that split into columns
            view = await http.get(f"/platform/v1/files/{file_id}/text")
            assert view.status_code == 200, view.text
            assert view.headers["content-type"] == f"{kind}; charset=utf-8"
            assert view.headers["resana-source-encoding"] == encoding
            assert not view.content.startswith(codecs.BOM_UTF8)
            rows = list(csv.reader(io.StringIO(view.content.decode("utf-8")), delimiter=separator))
            assert first_name in rows[1], (name, rows[1])
            assert hashlib.sha256((await raw.get(link)).content).hexdigest() == digest

            parsed = await http.post(
                "/platform/v1/documents/parse", json={"file_id": file_id, "retain": True}
            )
            assert parsed.status_code == 200, parsed.text
            assert parsed.json()["status"] == "parsed"
            assert first_name in parsed.json()["pages"][0], name

        # the same 1256 list sent in one multipart request is stored as sent too
        legacy = cases[1][2]
        direct = await http.post(
            "/platform/v1/files", files={"file": ("members.csv", legacy, "text/csv")}
        )
        assert direct.status_code == 201, direct.text
        assert direct.json()["source_encoding"] == "windows-1256"
        assert direct.json()["sha256"] == hashlib.sha256(legacy).hexdigest()

        # UTF-8 without a mark is UTF-8
        plain = "نام,شهر\nعلی,تهران\n".encode()
        upload = await ticket(http, "plain.csv", "text/csv", len(plain))
        assert (await raw.put(upload["upload_url"], content=plain)).status_code == 204
        info = (await http.get(f"/platform/v1/files/{upload['file_id']}")).json()
        assert info["source_encoding"] == "utf-8"
        assert info["sha256"] == hashlib.sha256(plain).hexdigest()

        # Latin-1 is not guessed: only text that reads as Persian or Arabic is taken as 1256
        latin = "name,city\r\nJosé,Montréal\r\n".encode("latin-1")
        upload = await ticket(http, "latin.csv", "text/csv", len(latin))
        refused = await raw.put(upload["upload_url"], content=latin)
        assert refused.status_code == 415, refused.text
        # nor is 1256 guessed for JSON, which must be UTF-8
        upload = await ticket(http, "members.json", "application/json", len(legacy))
        assert (await raw.put(upload["upload_url"], content=legacy)).status_code == 415

        # a photo is not text: no source encoding and no text view
        photo = await ticket(http, "photo.jpg", "image/jpeg", len(JPEG))
        assert (await raw.put(photo["upload_url"], content=JPEG)).status_code == 204
        info = (await http.get(f"/platform/v1/files/{photo['file_id']}")).json()
        assert info["source_encoding"] is None
        assert (await http.get(f"/platform/v1/files/{photo['file_id']}/text")).status_code == 415
