"""A real Core hiring invitation opened by the applicant and booked in Vaght.

Requires a disposable Core test harness, Vaght API install and a standalone Next build.
No third-party login, media call, public network request or external message is made.
"""

import asyncio
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from harness import Core, Person, _csrf, authorize, free_port, new_org, sign_up
from resana_core.models import Product
from shared_product import product, success
from test_hire_journey import national_id

pytestmark = pytest.mark.integration
ORIGIN = "https://vaght.example.test"
VIDEO = "https://video.example.test/interviews"


@asynccontextmanager
async def web_server(api: httpx.AsyncClient, core: Core) -> AsyncIterator[httpx.AsyncClient]:
    """Resolve the trusted test origin to a loopback port, with no external DNS."""
    server = Path(os.environ["VAGHT_TEST_NEXT_SERVER"])
    assert await asyncio.to_thread(server.is_file)
    port = free_port()
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(server),
        cwd=server.parent,
        env={
            **os.environ,
            "HOSTNAME": "127.0.0.1",
            "PORT": str(port),
            "APP_URL": ORIGIN,
            "SESSION_SECRET": secrets.token_urlsafe(42),
            "API_INTERNAL_URL": str(api.base_url),
            "OIDC_ISSUER": core.base_url,
            "NEXT_TELEMETRY_DISABLED": "1",
        },
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=35) as web:
            for _ in range(80):
                assert proc.returncode is None
                try:
                    await web.get("/favicon.ico")
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.15)
            yield web
    finally:
        if proc.returncode is None:
            proc.terminate()
            await proc.wait()


async def hire(core: Core, owner: Person, person: Person, staff: Person) -> tuple[str, str]:
    org = await new_org(core, owner, "Interview " + secrets.token_hex(4))
    panel = f"/orgs/{org}"
    csrf = _csrf((await owner.browser.get(panel + "/products")).text)
    requested = await core.http.post(
        f"/platform/v1/orgs/{org}/verification",
        headers=owner.auth(org),
        json={"legal_name": "Example Hiring", "national_id": national_id()},
    )
    assert requested.status_code == 201
    verified = await core.http.post(
        f"/platform/v1/admin/orgs/{org}/verification",
        headers=staff.auth(),
        json={"approve": True, "note": "Synthetic interview test"},
    )
    assert verified.status_code == 200
    created = await owner.browser.post(
        panel + "/jobs",
        data={
            "csrf": csrf,
            "title": "طراح محصول",
            "city": "تهران",
            "skills": "Figma, UI",
            "description": "طراحی محصول و بهبود تجربهٔ کاربر در فرایندهای استخدام برای تیم طراحی در تهران.",
            "minimum": "40000000",
            "maximum": "60000000",
        },
    )
    assert created.is_redirect
    pipeline = created.headers["location"]
    job = "/jobs/" + pipeline.split("?job=")[1]
    own_csrf = _csrf((await person.browser.get(job)).text)
    pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
    submitted = await person.browser.post(
        job + "/apply",
        data={"csrf": own_csrf, "consent": "yes", "cover_letter": "Experienced product designer"},
        files={"resume": ("portfolio.pdf", pdf, "application/pdf")},
    )
    assert submitted.is_redirect
    inbox = await owner.browser.get(pipeline)
    match = re.search(r'name="application" value="([^"]+)"', inbox.text)
    assert match
    ref = match.group(1)
    moved = await owner.browser.post(
        panel + job, data={"csrf": csrf, "application": ref, "stage": "interview"}
    )
    assert moved.is_redirect
    return org, ref


async def test_applicant_booked(core: Core, staff: Person) -> None:
    assert core.rt.settings.env == "test"
    for key in ("CORE_TEST_POSTGRES", "VAGHT_TEST_POSTGRES"):
        assert "test" in os.environ[key].rsplit("/", 1)[1]
    owner = await sign_up(core, "Example Recruiter")
    candidate = await sign_up(core, "Example Applicant")
    org, ref = await hire(core, owner, candidate, staff)
    print("Verified org, real vacancy, applicant consent and interview stage passed")
    auth = await authorize(
        core,
        owner.browser,
        "vaght-web",
        "openid profile email vaght.event_types:write vaght.event_types:read "
        "vaght.schedules:write vaght.schedules:read vaght.calendars:write "
        "vaght.bookings:read vaght.bookings:write vaght.links:write",
    )
    headers = {"Authorization": "Bearer " + auth, "X-Resana-Org": org}
    async with core.rt.sessionmaker() as session:
        product_row = await session.get(Product, "vaght")
        assert product_row
        assert product_row.app_url.rstrip("/") == ORIGIN
    async with product("vaght", core, WEB_URL=ORIGIN, JITSI_BASE_URL=VIDEO) as (api, _):

        async def create(path: str, payload: dict[str, Any]) -> dict[str, Any]:
            return success(
                await api.post(
                    "/v1/" + path,
                    headers={**headers, "Idempotency-Key": str(uuid4())},
                    json=payload,
                ),
                201,
            )

        await create(
            "host",
            {
                "display_name": "Example Host",
                "username": "host" + secrets.token_hex(4),
                "time_zone": "Asia/Tehran",
            },
        )
        calendar = await create("calendars", {"provider": "resana"})
        refreshed = await api.post(f"/v1/calendars/{calendar['id']}/resync", headers=headers)
        current = success(refreshed)
        assert current["status"] == "active"
        assert not current["last_error"]
        print("Resana calendar free_busy read succeeded over HTTP")
        event = await create(
            "event-types",
            {
                "slug": "video",
                "title": "Interview room",
                "locations": [{"kind": "jitsi"}],
                "durations": [30],
                "min_notice_min": 30,
                "buffer_after": 0,
            },
        )
        today = datetime.now(UTC).date()
        link = await create(
            "scheduling-links", {"event_type_id": event["id"], "max_uses": 1, "expires_in_days": 7}
        )
        target = link["url"]
        assert target.startswith(ORIGIN + "/l/")
        share = f"/orgs/{org}/applications/{ref}/invitations"
        csrf = _csrf((await owner.browser.get(f"/orgs/{org}/products")).text)
        sent = await owner.browser.post(
            share, data={"csrf": csrf, "link": target, "product": "vaght", "days": "7"}
        )
        assert sent.status_code == 303
        assert "invite_error" not in sent.headers["location"]
        account = "/account/applications"
        html = await candidate.browser.get(account)
        assert html.status_code == 200
        assert target not in html.text
        match = re.search(r"/invitations/(step_[A-Z0-9]+)", html.text)
        assert match
        reply = account + f"/{ref}/invitations/{match.group(1)}"
        opened = await candidate.browser.post(
            reply, data={"csrf": _csrf(html.text), "action": "open"}
        )
        assert opened.status_code == 303
        assert opened.headers["location"] == target
        assert opened.headers["referrer-policy"] == "no-referrer"
        path = urlsplit(opened.headers["location"]).path
        assert re.fullmatch(r"/l/[a-zA-Z0-9]{32}", path)
        print("Recruiter shared a real Vaght invitation and the applicant opened it privately")
        async with web_server(api, core) as web:
            page = await web.get(path)
            assert page.status_code == 200
            assert "Interview room" in page.text
            assert VIDEO not in page.text
            one_time = "/api/v/links/" + path.rsplit("/", 1)[1]
            details = success(await web.get(one_time))
            assert details["uses_left"] == 1
            days = success(
                await web.get(
                    f"/api/v/event-types/{event['id']}/slots",
                    params={
                        "from": (today + timedelta(days=2)).isoformat(),
                        "to": (today + timedelta(days=8)).isoformat(),
                        "tz": "Asia/Tehran",
                        "link_token": path.rsplit("/", 1)[1],
                    },
                )
            )["days"]
            times = [slot["start"] for day in days for slot in day["slots"]]
            assert len(times) >= 2
            payload = {
                "start": times[0],
                "guest": {
                    "name": "Example Applicant",
                    "phone": "09351112233",
                    "time_zone": "Asia/Tehran",
                    "locale": "en",
                },
            }
            booked = success(await web.post(one_time + "/select", json=payload), 201)
            room = booked["location"]["url"]
            assert room.startswith(VIDEO + "/vaght-")
            assert (await web.get(one_time)).status_code == 410
            assert (await web.post(one_time + "/select", json=payload)).status_code == 410
            host = success(await api.get("/v1/bookings/" + booked["id"], headers=headers))
            assert host["location"]["url"] == room
            assert host["status"] == "confirmed"
            manage = "/api/v/bookings/" + booked["manage_url"].rsplit("/", 1)[1]
            guest = success(await web.get(manage))
            assert guest["location"]["url"] == room
            manage_page = urlsplit(booked["manage_url"]).path
            assert f'href="{room}"' in (await web.get(manage_page)).text
            moved = success(await web.post(manage + "/reschedule", json={"start": times[-1]}))
            new_room = moved["location"]["url"]
            assert new_room.startswith(VIDEO + "/vaght-")
            assert room != new_room
            html_after_move = (await web.get(manage_page)).text
            assert f'href="{new_room}"' in html_after_move
            assert room not in html_after_move
            assert (
                await web.post(manage + "/cancel", json={"reason_code": "other"})
            ).status_code == 200
            assert new_room not in (await web.get(manage)).text
            assert new_room not in (await web.get(manage_page)).text
            assert (await web.get(one_time)).status_code == 410
            print(
                "Next /l route rendered, one-time booking confirmed, Jitsi matched, duplicate refused, cancelled link hidden"
            )
        done = await candidate.browser.post(
            reply, data={"csrf": _csrf(html.text), "action": "done"}
        )
        assert done.status_code == 303
    await owner.browser.aclose()
    await candidate.browser.aclose()
