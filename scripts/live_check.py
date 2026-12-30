"""Check a running development stack with fresh synthetic accounts.

Run ``make e2e`` for the browser suite, or ``make live`` for calendar, approval,
notification and event checks. Run from the Vaght checkout with the Compose
development stack up. Never point the stack at a real delivery service.
"""

import json
import os
import re
import secrets
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import core_session

CORE = core_session.CORE
API = core_session.API
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}")


def mcp(client: httpx.Client, headers: dict[str, str], name: str, args: dict[str, Any]) -> Any:
    reply = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
    )
    text = reply.text
    data = (
        json.loads(text)
        if text.lstrip().startswith("{")
        else json.loads(
            re.search(r"data: (.*)", text).group(1)  # type: ignore[union-attr]
        )
    )
    result = data.get("result") or {}
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    content = result.get("content") or [{}]
    return {
        "isError": result.get("isError"),
        "text": content[0].get("text"),
        "error": data.get("error"),
    }


def topic_events(topic: str) -> list[dict[str, Any]]:
    """Every event on a topic (rpk waits for more, so it is cut off after a few seconds)."""
    cmd = [
        "docker",
        "compose",
        "-f",
        "compose.yaml",
        "-f",
        "compose.core.yaml",
        "exec",
        "-T",
        "redpanda",
        "rpk",
        "topic",
        "consume",
        topic,
        "-o",
        "start",
        "-n",
        "500",
        "--format",
        "%v\\n",
    ]
    try:
        raw = subprocess.run(cmd, capture_output=True, text=True, timeout=12, check=False).stdout  # noqa: S603
    except subprocess.TimeoutExpired as expired:
        raw = (
            (expired.stdout or b"").decode()
            if isinstance(expired.stdout, bytes)
            else (expired.stdout or "")
        )
    events = []
    for line in raw.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def prepare(owner: core_session.Owner, username: str, *, seed: bool) -> tuple[dict[str, str], str]:
    """Create a real booking profile. Keep the editor's one free slot free."""
    headers = {"Authorization": f"Bearer {owner.token()}", "X-Resana-Org": owner.org}
    identity = (
        httpx.get(f"{CORE}/platform/v1/me", headers=headers, trust_env=False, timeout=20)
        .raise_for_status()
        .json()
    )
    with httpx.Client(base_url=API, headers=headers, trust_env=False, timeout=30) as host:
        me = host.get("/v1/me").raise_for_status().json()
        if not (
            identity["email_verified"]
            and identity["email"] == owner.email
            and me["user_id"] == identity["sub"]
            and me["org_id"] == owner.org
        ):
            raise RuntimeError("The Vaght session does not match its verified workspace")
        check("sign in through Core v2 and /v1/me", True)
        profile = (
            host.post(
                "/v1/host",
                json={
                    "username": username,
                    "display_name": "Mina Lane",
                    "time_zone": "Asia/Tehran",
                },
            )
            .raise_for_status()
            .json()
        )
        if profile["username"] != username:
            raise RuntimeError("Unexpected host address")
        check("host page exists", True)
        if not seed:
            return headers, ""
        event = (
            host.post(
                "/v1/event-types",
                json={
                    "slug": "consult",
                    "title": "Portfolio review",
                    "durations": [60],
                    "min_notice_min": 60,
                    "locations": [
                        {
                            "kind": "custom",
                            "label": "Studio",
                            "url": "https://meet.resana.test/portfolio",
                        }
                    ],
                },
            )
            .raise_for_status()
            .json()
        )
        check("event type", bool(event.get("id")))
        return headers, str(event["id"])


def guest_availability(web: httpx.Client, event: str) -> None:
    """Fail early if the guest calendar cannot reach the reservation store."""
    core_session.loopback(str(web.base_url))
    if not re.fullmatch(r"evt_[\w-]+", event):
        raise ValueError("Expected a freshly created event type.")
    zone = "Europe/Berlin"
    first = datetime.now(ZoneInfo(zone)).date().replace(day=1)
    # Match the English browser profile's calendar and choice of the fourth
    # available day, including when very little of the current month remains.
    for _ in range(2):
        response = web.get(
            f"/api/v/event-types/{event}/days",
            params={
                "month": first.strftime("%Y-%m"),
                "tz": zone,
                "cal": "gregorian",
                "duration_min": 60,
            },
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"Guest calendar returned {response.status_code}. "
                "Check the public API and Valkey reservation database."
            )
        data = response.json()
        if data.get("event_type_id") != event or data.get("tz") != zone:
            raise RuntimeError("Guest availability did not match the requested event and zone.")
        if sum(day["slots"] > 0 for day in data["days"]) >= 4:
            check("the public calendar offers at least four days", True)
            return
        first = (first + timedelta(days=32)).replace(day=1)
    raise RuntimeError("Not enough guest dates. Check the new host's schedule and event horizon.")


def browser() -> int:
    # Two owners let guests keep booking while the editor exercises every step,
    # including the single-active-event limit on an unmodified free plan.
    guest_profile = (
        "demo-host" if os.getenv("GITHUB_ACTIONS") == "true" else "visit-" + secrets.token_hex(6)
    )
    _, event = prepare(core_session.new_owner(), guest_profile, seed=True)
    with httpx.Client(base_url=core_session.WEB, trust_env=False, timeout=30) as guest:
        guest_availability(guest, event)
    editor = core_session.new_owner()
    editor_profile = "host-" + secrets.token_hex(6)
    prepare(editor, editor_profile, seed=False)
    environment = dict(
        os.environ,
        BASE_URL=core_session.WEB,
        E2E_CORE=CORE,
        E2E_EMAIL=editor.email,
        E2E_PASSWORD=editor.password,
        E2E_USERNAME=guest_profile,
        E2E_EDITOR=editor_profile,
        E2E_DISPOSABLE="1",
    )
    command = [
        "pnpm",
        "--filter",
        "web",
        "e2e",
        "--project=desktop-fa",
        "--project=mobile-fa",
        "--project=desktop-en",
    ]
    return subprocess.run(command, check=False, env=environment).returncode  # noqa: S603


def main() -> int:
    owner = core_session.new_owner()
    username = "live-" + secrets.token_hex(6)
    auth, et = prepare(owner, username, seed=True)
    mcp_user = owner.token(resource=f"{CORE}/mcp")
    host = httpx.Client(base_url=API, headers=auth, trust_env=False, timeout=30)
    guest = httpx.Client(
        base_url=API, headers={"X-Vaght-Device": uuid.uuid4().hex}, trust_env=False, timeout=30
    )
    links = host.get("/v1/calendars").json()["items"]
    if not any(c["provider"] == "resana" for c in links):
        host.post("/v1/calendars", json={"provider": "resana", "write_target": True})
    links = host.get("/v1/calendars").json()["items"]
    resana = next((c for c in links if c["provider"] == "resana"), None)
    check(
        "Resana calendar connected and synced",
        resana is not None and resana["status"] == "active",
        str(resana and resana["last_synced_at"]),
    )

    # --- a guest books -------------------------------------------------------------------------
    page = guest.get(f"/v1/public/pages/{username}")
    check("public page", page.status_code == 200 and bool(page.json().get("event_types")))
    today = datetime.now(UTC).date()
    slot = None
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        found = guest.get(
            f"/v1/public/event-types/{et}/slots",
            params={"from": day, "to": day, "tz": "Europe/Berlin", "cal": "gregorian"},
        ).json()
        slots = [s for d in found["days"] for s in d["slots"]]
        if slots:
            slot = slots[len(slots) // 2]
            break
    check(
        "free times in the guest's zone",
        slot is not None,
        f"{slot and slot['local']} Berlin = {slot and slot['host_local']} Tehran",
    )
    if slot is None:
        return 1
    key = uuid.uuid4().hex
    guest_phone = "09" + str(uuid.uuid4().int % 10**9).zfill(9)
    guest_phone_2 = "09" + str(uuid.uuid4().int % 10**9).zfill(9)
    payload = {
        "event_type_id": et,
        "start": slot["start"],
        "guest": {
            "name": "سامان احمدی",
            "phone": guest_phone,
            "email": "guest@resana.test",
            "time_zone": "Europe/Berlin",
            "locale": "fa",
        },
        "location_choice": "custom",
    }
    booked = guest.post("/v1/public/bookings", headers={"Idempotency-Key": key}, json=payload)
    check("guest booking is confirmed (201)", booked.status_code == 201, booked.text[:120])
    booking = booked.json()
    replay = guest.post("/v1/public/bookings", headers={"Idempotency-Key": key}, json=payload)
    check(
        "same Idempotency-Key replays the booking",
        replay.status_code in (200, 201) and replay.json().get("id") == booking.get("id"),
    )
    clash = guest.post(
        "/v1/public/bookings",
        json={
            "event_type_id": et,
            "start": slot["start"],
            "guest": {
                "name": "دیگری",
                "phone": guest_phone_2,
                "time_zone": "Asia/Tehran",
                "locale": "fa",
            },
        },
    )
    check(
        "the same time is taken (409 slot-unavailable, with alternatives)",
        clash.status_code == 409 and bool(clash.json().get("alternatives")),
        clash.json().get("type", "").rsplit("/", 1)[-1],
    )

    # --- a phone code (Core's OTP, the SMS read from Mailpit) -----------------------------------
    otp_slug = f"otp-{uuid.uuid4().hex[:6]}"
    made_otp = host.post(
        "/v1/event-types",
        json={
            "slug": otp_slug,
            "title": "تأیید شماره",
            "durations": [30],
            "min_notice_min": 60,
            "require_phone_otp": True,
            "locations": [
                {"kind": "custom", "label": "لینک", "url": "https://meet.resana.test/otp"}
            ],
        },
    )
    otp_type = made_otp.json()
    # the free plan has one event type: ask for the code on that one, and put it back afterwards
    borrowed = made_otp.status_code == 402
    if borrowed:
        first_type = host.get(f"/v1/event-types/{et}")
        turned_on = host.patch(
            f"/v1/event-types/{et}",
            json={"require_phone_otp": True},
            headers={"If-Match": first_type.headers.get("etag", '"1"')},
        )
        check("the free plan's one event type asks for a code", turned_on.status_code == 200)
        otp_type = {"id": et}
    otp_slot = None
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        found = guest.get(
            f"/v1/public/event-types/{otp_type['id']}/slots",
            params={"from": day, "to": day, "tz": "Asia/Tehran", "cal": "jalali"},
        ).json()
        options = [s for d in found["days"] for s in d["slots"]]
        if options:
            otp_slot = options[0]
            break
    phone = "09" + str(int(uuid.uuid4().int % 10**9)).zfill(9)
    otp_body = {
        "event_type_id": otp_type["id"],
        "start": (otp_slot or {}).get("start"),
        "guest": {"name": "مهمان", "phone": phone, "time_zone": "Asia/Tehran", "locale": "fa"},
    }
    needs = guest.post("/v1/public/bookings", json=otp_body)
    check(
        "a booking without the code is refused (403 otp-required)",
        needs.status_code == 403 and needs.json().get("type", "").endswith("/otp-required"),
        needs.text[:100],
    )
    sent = guest.post("/v1/public/otp", json={"event_type_id": otp_type["id"], "phone": phone})
    check("the code is requested (201)", sent.status_code == 201, sent.text[:120])
    digits = "98" + phone[1:]
    code = core_session.mailbox_code(f"{digits}@sms.localhost")
    check("the SMS reached Mailpit through Core", bool(code))
    wrong = guest.post(
        "/v1/public/otp/verify",
        json={
            "otp_id": sent.json().get("otp_id", ""),
            "code": "000000" if code != "000000" else "111111",
        },
    )
    check("a wrong code is refused", wrong.status_code in (400, 422), str(wrong.status_code))
    right = guest.post(
        "/v1/public/otp/verify", json={"otp_id": sent.json().get("otp_id", ""), "code": code or ""}
    )
    check(
        "the right code gives a token",
        right.status_code == 200 and bool(right.json().get("otp_token")),
    )
    confirmed = guest.post(
        "/v1/public/bookings",
        json={**otp_body, "otp_token": right.json().get("otp_token")},
    )
    check(
        "the booking with the token is confirmed (201)",
        confirmed.status_code == 201,
        confirmed.text[:100],
    )
    current = host.get(f"/v1/event-types/{otp_type['id']}")
    archived = host.patch(
        f"/v1/event-types/{otp_type['id']}",
        json={"require_phone_otp": False} if borrowed else {"status": "archived"},
        headers={"If-Match": current.headers.get("etag", '"1"')},
    )
    check(
        "the event type is as before" if borrowed else "the throw-away event type is archived",
        archived.status_code == 200,
        str(archived.status_code),
    )

    # --- the booking reaches the host's calendar and the guest's mail ----------------------------
    detail = host.get(f"/v1/bookings/{booking['id']}").json()
    check("booking in the host list", detail.get("status") == "confirmed")
    # The Compose scheduler runs reminders every 30 seconds. Match this
    # booking rather than another host alert from the OTP exercise.
    deadline = time.monotonic() + 65
    notified = False
    with httpx.Client(base_url=CORE, headers=auth, trust_env=False, timeout=10) as inbox:
        while time.monotonic() < deadline:
            seen = inbox.get(
                "/platform/v1/notifications", params={"product": "vaght"}
            ).raise_for_status()
            if any(
                n.get("org_id") == owner.org
                and n.get("kind") == "vaght.host_new_booking"
                and (n.get("link") or "").endswith(f"/app/bookings/{booking['id']}")
                for n in seen.json()["items"]
            ):
                notified = True
                break
            time.sleep(1)
    check("the host's in-app notification reached Core", notified)

    # --- tools through Core's MCP gateway ------------------------------------------------------
    gw = httpx.Client(base_url=CORE, trust_env=False, timeout=60)
    h = {
        "Authorization": f"Bearer {mcp_user}",
        "X-Resana-Org": owner.org,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    listed = mcp(gw, h, "vaght.list_event_types", {"username": username})
    check(
        "vaght.list_event_types through the gateway",
        bool(listed.get("event_types")),
        str([e.get("id") for e in listed.get("event_types", [])]),
    )
    start = datetime.fromisoformat(slot["start"].replace("Z", "+00:00"))
    avail = mcp(
        gw,
        h,
        "vaght.find_availability",
        {
            "target": {"username": username, "event_slug": "consult"},
            "from": (start - timedelta(days=1)).isoformat(),
            "to": (start + timedelta(days=2)).isoformat(),
            "tz": "Asia/Tehran",
        },
    )
    free = avail.get("slots") or []
    check("vaght.find_availability through the gateway", bool(free), f"{len(free)} slots")
    want = next((s for s in free if s["start"] != slot["start"]), free[0])
    args = {"event_type_id": et, "start": want["start"], "note": "live check"}
    first = mcp(gw, h, "vaght.create_booking", args)
    pending = (
        first.get("status") in ("pending_approval",) or "approval" in json.dumps(first).lower()
    )
    check(
        "vaght.create_booking waits for approval (nothing booked)",
        pending,
        json.dumps(first, ensure_ascii=False)[:200],
    )
    approval_id = (
        first.get("approval_id") or (re.search(r"apr_\w+", json.dumps(first)) or [None])[0]
    )
    check("the approval is addressable", bool(approval_id))
    if approval_id:
        decided = httpx.post(
            f"{CORE}/platform/v1/approvals/{approval_id}/decision",
            json={"decision": "approved"},
            headers=auth,
            trust_env=False,
            timeout=30,
        )
        check(
            "the person approves it in Core",
            decided.status_code in (200, 201),
            str(decided.status_code),
        )
        done = mcp(gw, h, "vaght.create_booking", args)
        check(
            "the approved call books it",
            bool(done.get("booking_id")) or done.get("status") == "confirmed",
            json.dumps(done, ensure_ascii=False)[:200],
        )
    listed_b = mcp(gw, h, "vaght.list_bookings", {"role": "host"})
    check(
        "vaght.list_bookings hides contacts",
        guest_phone not in json.dumps(listed_b) and "guest@resana.test" not in json.dumps(listed_b),
    )

    # --- events ----------------------------------------------------------------------------------
    time.sleep(4)
    events = topic_events("vaght.booking")
    mine = [e for e in events if (e.get("data") or {}).get("booking_id") == booking["id"]]
    check(
        "vaght.booking.created in Redpanda",
        any(e["type"] == "vaght.booking.created" for e in mine),
        f"{len(events)} events on the topic",
    )
    check(
        "event carries no contact data",
        all("phone" not in json.dumps(e) and guest_phone not in json.dumps(e) for e in events),
    )

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(browser() if sys.argv[1:] == ["--browser"] else main())
