"""Exercise Core and Vaght over HTTP. Only the Google OAuth and Calendar transport is replaced.

Run with Core's integration harness and isolated test databases as in docs/external-core.md.
"""

import asyncio
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from harness import Core, _csrf, authorize, new_org, sign_up
from pydantic import SecretStr
from resana_core.models import Product
from resana_core.services.google_links import BUSY, CALLBACK, WRITE
from shared_product import product, success

pytestmark = pytest.mark.integration
MEET = "https://meet.google.com/abc-defg-hij"


class Google:
    """An isolated OAuth peer. Refuse unexpected operations and guest invitations."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.busy: list[dict[str, str]] = []
        self.deleted = 0
        self.lose_response = False

    def respond(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            params = parse_qs(request.content.decode())
            assert params["code"] == ["synthetic"]
            assert len(params["code_verifier"][0]) >= 43
            return httpx.Response(
                200,
                json={
                    "access_token": "synthetic-access",
                    "refresh_token": "synthetic-refresh",
                    "expires_in": 3600,
                    "scope": f"{BUSY} {WRITE}",
                },
            )
        assert request.url.host == "www.googleapis.com"
        assert request.headers["Authorization"] == "Bearer synthetic-access"
        if request.url.path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": {"primary": {"busy": self.busy}}})
        if request.method == "POST":
            assert request.url.params["conferenceDataVersion"] == "1"
            assert request.url.params["sendUpdates"] == "none"
            event = json.loads(request.content)
            assert "attendees" not in event
            assert event["conferenceData"]["createRequest"]["requestId"]
            event.update(
                status="confirmed",
                etag='"one"',
                conferenceData={
                    "createRequest": {"status": {"statusCode": "success"}},
                    "conferenceSolution": {"key": {"type": "hangoutsMeet"}},
                    "entryPoints": [{"entryPointType": "video", "uri": MEET}],
                },
            )
            self.created.append(event)
            if self.lose_response:
                raise httpx.ReadTimeout("synthetic response loss", request=request)
            return httpx.Response(200, json=event)
        assert request.url.path.endswith(self.created[-1]["id"])
        if request.method == "GET":
            return httpx.Response(200, json=self.created[-1])
        assert request.method == "DELETE"
        assert request.headers["If-Match"] == '"one"'
        self.deleted += 1
        return httpx.Response(204)


async def test_google_meet(core: Core, monkeypatch: pytest.MonkeyPatch) -> None:
    assert core.rt.settings.env == "test"
    for name in ("CORE_TEST_POSTGRES", "VAGHT_TEST_POSTGRES"):
        assert "test" in os.environ[name].rsplit("/", 1)[1]
    person = await sign_up(core, "Example Host")
    org = await new_org(core, person, "Vaght calendar " + secrets.token_hex(4))
    token = await authorize(
        core,
        person.browser,
        "vaght-web",
        "openid profile email core.connections:write vaght.calendars:write "
        "vaght.event_types:write vaght.event_types:read vaght.schedules:write "
        "vaght.schedules:read vaght.bookings:read vaght.bookings:write",
    )
    headers = {"Authorization": "Bearer " + token, "X-Resana-Org": org}
    async with core.rt.sessionmaker() as session:
        vaght = await session.get(Product, "vaght")
        assert vaght
        assert vaght.app_url
        origin = vaght.app_url.rstrip("/")
    google = Google()
    monkeypatch.setattr(core.rt.settings, "google_calendar_client_id", "synthetic-client")
    monkeypatch.setattr(
        core.rt.settings, "google_calendar_client_secret", SecretStr(secrets.token_hex(24))
    )
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(google.respond)) as upstream,
        product("vaght", core, GOOGLE_CALENDAR="true", WEB_URL=origin) as (api, worker),
    ):
        monkeypatch.setattr(core.rt, "http", upstream)

        async def post(path: str, body: dict[str, Any], code: int = 201) -> dict[str, Any]:
            caller = {} if path.startswith("public/") else headers
            response = await api.post(
                "/v1/" + path, json=body, headers={**caller, "Idempotency-Key": str(uuid4())}
            )
            assert response.status_code == code, (path.split("/")[0], response.status_code)
            assert "synthetic-access" not in response.text
            assert "synthetic-refresh" not in response.text
            return response.json()

        await post(
            "host",
            {
                "username": "host" + secrets.token_hex(4),
                "display_name": "Example",
                "time_zone": "Asia/Tehran",
            },
        )
        link = await post(
            "calendars",
            {
                "provider": "google",
                "scope_level": "events",
                "write_target": True,
                "return_to": origin + "/en/app/calendars",
            },
        )
        assert link["status"] == "pending"
        assert not link["write_target"]
        url = link["authorize_url"]
        assert url == core.base_url + "/calendar/google/connect/" + link["connection_id"]
        html = await person.browser.get(url)
        assert html.status_code == 200
        redirect = await person.browser.post(url, data={"csrf": _csrf(html.text)})
        assert redirect.status_code == 303
        google_url = urlsplit(redirect.headers["location"])
        assert google_url.netloc == "accounts.google.com"
        query = parse_qs(google_url.query)
        assert query["scope"] == [f"{BUSY} {WRITE}"]
        assert query["redirect_uri"] == [core.base_url + CALLBACK]
        done = await person.browser.get(
            CALLBACK, params={"state": query["state"][0], "code": "synthetic"}
        )
        assert done.status_code == 303
        assert done.headers["location"] == origin + "/en/app/calendars"
        sync_path = f"calendars/{link['id']}/resync"
        current = await post(sync_path, {}, 200)
        assert current["status"] == "active"
        assert current["write_target"]
        print("Core sign-up, PKCE, Vaght personal grant, OAuth callback and sync passed")
        event = await post(
            "event-types",
            {
                "slug": "interview",
                "title": "Interview",
                "locations": [{"kind": "meet"}],
                "durations": [60],
                "min_notice_min": 60,
                "buffer_after": 0,
            },
        )
        today = datetime.now(UTC).date()
        dates = {
            "from": (today + timedelta(days=2)).isoformat(),
            "to": (today + timedelta(days=8)).isoformat(),
            "tz": "Asia/Tehran",
        }

        async def slots() -> list[str]:
            response = await api.get(f"/v1/public/event-types/{event['id']}/slots", params=dates)
            return [slot["start"] for day in success(response)["days"] for slot in day["slots"]]

        before = await slots()
        assert len(before) > 4
        google.busy = [
            {
                "start": before[0],
                "end": (datetime.fromisoformat(before[0]) + timedelta(hours=1)).isoformat(),
            }
        ]
        assert (await post(sync_path, {}, 200))["busy_periods"] == 1
        assert before[0] not in await slots()
        booking = await post(
            "public/bookings",
            {
                "event_type_id": event["id"],
                "start": before[-1],
                "guest": {
                    "name": "Example Guest",
                    "phone": "09351112233",
                    "time_zone": "Asia/Tehran",
                    "locale": "en",
                },
            },
        )
        assert booking["status"] == "confirmed"
        assert booking["calendar_write"] == "pending"
        manage = "public/bookings/" + booking["manage_url"].rsplit("/", 1)[1]
        async with worker():
            for _ in range(40):
                await asyncio.sleep(0.5)
                guest = success(await api.get("/v1/" + manage))
                if guest.get("calendar_write") == "ok":
                    break
            assert len(google.created) == 1
            assert manage.rsplit("/", 1)[1] not in json.dumps(google.created)
            assert guest["location"]["url"] == MEET
            host = success(await api.get(f"/v1/bookings/{booking['id']}", headers=headers))
            assert host["location"]["url"] == MEET
            assert host["calendar_write"] == "ok"
            print(
                "Busy interval removed from slots, worker made one Meet link visible to host and guest"
            )
            await post(manage + "/cancel", {"reason_code": "other"}, 200)
            for _ in range(30):
                if google.deleted:
                    break
                await asyncio.sleep(0.5)
            assert google.deleted == 1

            # Google accepted the event but the response was lost. The only identifier
            # shared with Core is the original idempotent creation request ID.
            google.lose_response = True
            second = await post(
                "public/bookings",
                {
                    "event_type_id": event["id"],
                    "start": before[-2],
                    "guest": {
                        "name": "Another Guest",
                        "phone": "09351112244",
                        "time_zone": "Asia/Tehran",
                        "locale": "en",
                    },
                },
            )
            for _ in range(30):
                if len(google.created) == 2:
                    break
                await asyncio.sleep(0.5)
            assert len(google.created) == 2
            assert google.created[0]["id"] != google.created[1]["id"]
            second_path = "public/bookings/" + second["manage_url"].rsplit("/", 1)[1]
            assert (await api.get("/v1/" + second_path)).json()["calendar_write"] == "pending"
            await post(second_path + "/cancel", {"reason_code": "other"}, 200)
            for _ in range(30):
                if google.deleted == 2:
                    break
                await asyncio.sleep(0.5)
            assert google.deleted == 2
            print(
                "Google accepted a second event, its response was lost, and cancellation recovered it"
            )
        assert MEET not in (await api.get("/v1/" + manage)).text
        assert (await api.delete(f"/v1/calendars/{link['id']}", headers=headers)).status_code == 204
        remaining = success(
            await core.http.get("/platform/v1/connections?kind=google_calendar", headers=headers)
        )
        assert not remaining["items"]
        print(
            "Vaght cancellation deleted the owned event once and disconnect removed the Core grant"
        )
    await person.browser.aclose()
