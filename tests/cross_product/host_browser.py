"""Real Core PKCE session, Vaght HTTP server, Next host controls and guest API."""

import asyncio
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import shared_product
from harness import Core, authorize, new_org, sign_up
from shared_product import product, success


async def test_edit_and_decide(core: Core, monkeypatch):
    assert core.rt.settings.env == "test"
    assert "test" in os.environ["VAGHT_TEST_POSTGRES"].rsplit("/", 1)[-1]
    root = Path(os.environ["VAGHT_TEST_ROOT"])
    monkeypatch.setattr(shared_product, "free_port", lambda: 9500)
    user = await sign_up(core, "Review Host")
    try:
        org = await new_org(core, user, "Interview " + secrets.token_hex(4))
        scopes = (
            "openid profile email vaght.event_types:write vaght.event_types:read "
            "vaght.schedules:write vaght.schedules:read vaght.bookings:read "
            "vaght.bookings:write vaght.availability:read vaght.calendars:write"
        )
        token = await authorize(core, user.browser, "vaght-web", scopes)
        headers = {"Authorization": "Bearer " + token, "X-Resana-Org": org}
        username = "host" + secrets.token_hex(4)

        async def browser(task, entity, manage_token=None):
            proc = await asyncio.create_subprocess_exec(
                "node",
                "scripts/host-workflow.mjs",
                cwd=root / "apps/web",
                stdin=asyncio.subprocess.PIPE,
            )
            payload = json.dumps([org, token, task, entity, manage_token, username])
            await proc.communicate(payload.encode())
            assert proc.returncode == 0, task

        async with product("vaght", core) as (api, _):

            async def post(path, body, signed=True):
                response = await api.post(
                    "/v1/" + path,
                    headers={**(headers if signed else {}), "Idempotency-Key": str(uuid4())},
                    json=body,
                )
                if response.status_code != 201:
                    print(path, response.status_code, response.json().get("code"))
                return success(response, 201)

            await post(
                "host",
                {
                    "username": username,
                    "display_name": "Review Host",
                    "time_zone": "Asia/Tehran",
                },
            )
            event = await post(
                "event-types",
                {
                    "slug": "interview",
                    "title": "Support interview",
                    "durations": [60],
                    "locations": [
                        {"kind": "in_person", "address": "Main office"},
                        {"kind": "phone", "phone_by": "guest"},
                        {"kind": "custom", "label": "Branch", "address": "Second office"},
                    ],
                    "questions": [{"id": "topic", "label_fa": "موضوع", "label_en": "Topic"}],
                    "slot_step_min": 25,
                    "min_notice_min": 60,
                },
            )
            print("Core PKCE, organization, host and event created", flush=True)
            await browser("edit", event["id"])
            current = success(await api.get("/v1/event-types/" + event["id"], headers=headers))
            assert current["title"] == "Support interview · revised"
            assert current["requires_approval"] and current["slot_step_min"] == 25
            assert [x["kind"] for x in current["locations"]] == ["in_person", "phone", "custom"]
            assert current["locations"][2]["address"] == "Second office"
            assert current["questions"][0]["id"] == "topic"
            assert current["questions"][1]["id"].startswith("q_")
            assert current["questions"][1]["label_fa"] == "زمان مناسب برای شروع"
            print(
                "Persisted 3 locations, 25-minute interval, new question, original question ID and approval rule",
                flush=True,
            )
            today = datetime.now(UTC).date()
            days = success(
                await api.get(
                    f"/v1/public/event-types/{event['id']}/slots",
                    params={
                        "from": (today + timedelta(days=2)).isoformat(),
                        "to": (today + timedelta(days=8)).isoformat(),
                        "tz": "Asia/Tehran",
                    },
                )
            )["days"]
            slots = [s["start"] for day in days for s in day["slots"]]
            assert len(slots) > 5
            for start, task, expected in [
                (slots[0], "approve", "confirmed"),
                (slots[-1], "decline", "cancelled"),
            ]:
                item = await post(
                    "public/bookings",
                    {
                        "event_type_id": event["id"],
                        "start": start,
                        "location_choice": "custom",
                        "guest": {
                            "name": "Guest",
                            "phone": "09351112233",
                            "time_zone": "Asia/Tehran",
                            "locale": "en",
                        },
                    },
                    False,
                )
                assert item["status"] == "pending_approval"
                path = "/v1/bookings/" + item["id"]
                assert (await api.post(path + "/attended", headers=headers)).status_code == 409
                manage_token = item["manage_url"].rsplit("/", 1)[-1]
                guest = "/v1/public/bookings/" + manage_token
                pending_ics = await api.get(guest + "/ics")
                assert "STATUS:TENTATIVE" in pending_ics.text.splitlines()
                await browser(task, item["id"], manage_token)
                assert success(await api.get(path, headers=headers))["status"] == expected
                assert success(await api.get(guest))["status"] == expected
                decided_ics = await api.get(guest + "/ics")
                assert f"STATUS:{expected.upper()}" in decided_ics.text.splitlines()
                print("Guest calendar tentative to", expected, flush=True)
                assert (await api.post(path + "/attended", headers=headers)).status_code == 409
                print(
                    task, "verified in host and guest API, premature attendance refused", flush=True
                )
    finally:
        await user.browser.aclose()
