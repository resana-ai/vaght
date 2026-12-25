"""Use the real HTTP services, databases, worker and OAuth. Intercept only Zoom's HTTPS."""

import asyncio
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
from harness import Core, authorize, new_org, sign_up
from pydantic import SecretStr
from resana_core.settings import ZoomAccount
from shared_product import product, success

pytestmark = pytest.mark.integration


async def test_managed_zoom(core: Core, monkeypatch: pytest.MonkeyPatch) -> None:
    assert core.rt.settings.env == "test"
    for name in ("CORE_TEST_POSTGRES", "VAGHT_TEST_POSTGRES"):
        assert "test" in os.environ[name].rsplit("/", 1)[1]
    person = await sign_up(core, "Example Host")
    org = await new_org(core, person, "Vaght Zoom " + secrets.token_hex(4))
    token = await authorize(
        core,
        person.browser,
        "vaght-web",
        "openid profile email vaght.event_types:write vaght.event_types:read "
        "vaght.schedules:write vaght.schedules:read vaght.bookings:read vaght.bookings:write",
    )
    headers = {"Authorization": "Bearer " + token, "X-Resana-Org": org}
    records: list[dict[str, Any]] = []
    deleted: list[str] = []

    async def external(req: httpx.Request) -> httpx.Response:
        if req.url.host == "zoom.us":
            assert req.url.path == "/oauth/token"
            assert parse_qs(req.content.decode()) == {
                "grant_type": ["account_credentials"],
                "account_id": ["customer"],
            }
            return httpx.Response(200, json={"access_token": "provider-grant"})
        assert req.url.host == "api.zoom.us"
        assert req.headers["authorization"] == "Bearer provider-grant"
        if req.method == "POST":
            assert req.url.path == "/v2/users/zoom_host/meetings"
            body = json.loads(req.content)
            assert person.user_id not in str(body) and person.email not in str(body)
            assert "Example Guest" not in str(body) and "09351112233" not in str(body)
            assert body["duration"] == 60
            assert body["settings"]["waiting_room"]
            assert not body["settings"]["join_before_host"]
            number = 9012345678 + len(records)
            event = {
                **body,
                "id": number,
                "host_id": "zoom_host",
                "join_url": f"https://us04web.zoom.us/j/{number}?pwd=onlytest",
                "start_url": "private-never-store",
            }
            records.append(event)
            return httpx.Response(201, json=event)
        if req.method == "DELETE":
            deleted.append(req.url.path)
            return httpx.Response(204)
        assert req.method == "GET"
        if req.url.path.endswith("/meetings"):
            return httpx.Response(200, json={"meetings": records})
        event = next(row for row in records if req.url.path.endswith("/" + str(row["id"])))
        return httpx.Response(200, json=event)

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(external)) as upstream,
        product("vaght", core, ZOOM_MANAGED_ENABLED="true") as (api, worker),
    ):
        monkeypatch.setattr(core.rt, "http", upstream)

        async def post(path: str, body: dict[str, Any], code: int = 201) -> dict[str, Any]:
            caller = {} if path.startswith("public/") else headers
            response = await api.post(
                "/v1/" + path, json=body, headers={**caller, "Idempotency-Key": str(uuid4())}
            )
            assert response.status_code == code, (path.split("/")[0], response.status_code)
            assert "private-never-store" not in response.text
            return response.json()

        await post(
            "host",
            {
                "username": "host" + secrets.token_hex(4),
                "display_name": "Example",
                "time_zone": "Asia/Tehran",
            },
        )

        async def enabled() -> bool:
            data = success(await api.get("/v1/me", headers=headers))
            return data["providers"]["zoom_managed"]

        assert not await enabled()
        account = ZoomAccount(
            account_id="customer",
            client_id="app",
            client_secret=SecretStr(secrets.token_urlsafe(16)),
            hosts={person.user_id: "zoom_host"},
        )
        monkeypatch.setattr(core.rt.settings, "zoom_accounts", {org: account})
        assert await enabled()
        print("Core sign-up, PKCE, Vaght host and enrollment checks passed")
        event = await post(
            "event-types",
            {
                "slug": "interview",
                "title": "Interview",
                "locations": [{"kind": "zoom_managed"}],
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
        response = await api.get(f"/v1/public/event-types/{event['id']}/slots", params=dates)
        slots = [slot["start"] for day in success(response)["days"] for slot in day["slots"]]
        assert len(slots) > 5
        booking = await post(
            "public/bookings",
            {
                "event_type_id": event["id"],
                "start": slots[0],
                "guest": {
                    "name": "Example Guest",
                    "phone": "09351112233",
                    "time_zone": "Asia/Tehran",
                    "locale": "en",
                },
            },
        )
        assert booking["status"] == "confirmed" and booking["calendar_write"] == "pending"
        assert not booking["location"].get("url")
        manage = "public/bookings/" + booking["manage_url"].rsplit("/", 1)[1]

        async def joined(identifier: str, expected: int) -> None:
            for _ in range(60):
                await asyncio.sleep(0.5)
                guest = success(await api.get("/v1/" + manage))
                if guest.get("calendar_write") == "ok":
                    break
            assert len(records) == expected
            assert manage.rsplit("/", 1)[1] not in json.dumps(records)
            host = success(await api.get("/v1/bookings/" + identifier, headers=headers))
            for payload in (guest, host):
                assert "private-never-store" not in json.dumps(payload)
                assert payload["location"]["url"] == records[-1]["join_url"]

        async with worker():
            await joined(booking["id"], 1)
            moved = await post(manage + "/reschedule", {"start": slots[-1]}, 200)
            await joined(moved["id"], 2)
            assert records[0]["join_url"] != records[1]["join_url"]
            assert (
                "zoom.us"
                not in (await api.get("/v1/bookings/" + booking["id"], headers=headers)).text
            )
            await post(manage + "/cancel", {"reason_code": "other"}, 200)
            assert "zoom.us" not in (await api.get("/v1/" + manage)).text
            for _ in range(50):
                if len(deleted) == 2:
                    break
                await asyncio.sleep(0.5)
            assert sorted(deleted) == sorted("/v2/meetings/" + str(row["id"]) for row in records)
            print(
                "Managed Zoom created two private meetings, rotated on reschedule and deleted both"
            )
    await person.browser.aclose()
