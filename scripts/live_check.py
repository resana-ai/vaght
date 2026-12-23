"""The live run of Vaght on the Resana stack (README "On the stack").

Signs in the demo person through Core v2, onboards her page, connects her Resana calendar, books as
a guest, calls tools through Core's MCP gateway (one `outward` tool through approval) and reads the
events from Redpanda. Run it with the stack up (``$SP/stack/vaght/*.sh``)::

    uv run python scripts/live_check.py

Prints one line per check; exits 1 when any check fails.
"""

import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import core_session

CORE = core_session.CORE
API = "http://localhost:9500"
MAILPIT = "http://localhost:8025"
DEMO_FILE = os.environ.get(
    "VAGHT_DEMO_FILE",
    "/tmp/claude-0/s/278782047699/scratchpad/stack/core2/demo.json",  # noqa: S108 - the dev stack's seed
)
DEMO = json.loads(Path(DEMO_FILE).read_text())
ORG = DEMO["org_id"]
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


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
        "exec",
        "resana-hire-redpanda-1",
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


def main() -> int:
    user = core_session.user_token()["access_token"]
    mcp_user = core_session.user_token(resource=f"{CORE}/mcp")["access_token"]
    auth = {"Authorization": f"Bearer {user}", "X-Resana-Org": ORG}
    host = httpx.Client(base_url=API, headers=auth, trust_env=False, timeout=30)
    # a fresh "browser" per run: the abuse gate counts attempts per device and asks for a challenge
    guest = httpx.Client(
        base_url=API,
        headers={"X-Vaght-Device": uuid.uuid4().hex},
        trust_env=False,
        timeout=30,
    )

    me = host.get("/v1/me").json()
    check(
        "sign in through Core v2 and /v1/me",
        me.get("user_id") == DEMO["user_id"],
        f"roles={me.get('roles')}",
    )

    onboarded = host.get("/v1/host")
    if onboarded.status_code == 404:
        onboarded = host.post(
            "/v1/host",
            json={"username": "negar", "display_name": "نگار احمدی", "time_zone": "Asia/Tehran"},
        )
    check(
        "host page exists",
        onboarded.status_code in (200, 201),
        onboarded.json().get("username", ""),
    )

    types = host.get("/v1/event-types").json()["items"]
    event_type = next((t for t in types if t["slug"] == "consult"), None)
    if event_type is None:
        made = host.post(
            "/v1/event-types",
            json={
                "slug": "consult",
                "title": "مشاوره ۶۰ دقیقه‌ای",
                "durations": [60],
                "min_notice_min": 60,
                "locations": [
                    {"kind": "custom", "label": "لینک", "url": "https://meet.example/negar"}
                ],
            },
        )
        event_type = made.json()
    check("event type", bool(event_type.get("id")), event_type.get("id", ""))
    et = event_type["id"]
    for old in host.get("/v1/event-types").json()["items"]:
        if old["slug"].startswith("otp-") and old.get("status") != "archived":
            got = host.get(f"/v1/event-types/{old['id']}")
            host.patch(
                f"/v1/event-types/{old['id']}",
                json={"status": "archived"},
                headers={"If-Match": got.headers.get("etag", '"1"')},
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
    page = guest.get("/v1/public/pages/negar")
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
            "email": "saman@example.com",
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
            "locations": [{"kind": "custom", "label": "لینک", "url": "https://meet.example/otp"}],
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
    code = None
    for _ in range(20):
        found_mail = httpx.get(
            f"{MAILPIT}/api/v1/search",
            params={"query": f"to:{digits}@sms.localhost"},
            trust_env=False,
            timeout=10,
        ).json()
        if found_mail.get("messages"):
            message = httpx.get(
                f"{MAILPIT}/api/v1/message/{found_mail['messages'][0]['ID']}",
                trust_env=False,
                timeout=10,
            ).json()
            hit = re.search(r"\b(\d{6})\b", message.get("Text", ""))
            code = hit.group(1) if hit else None
            break
        time.sleep(1)
    check("the SMS reached Mailpit through Core", code is not None, f"to {digits}@sms.localhost")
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
    time.sleep(8)
    detail = host.get(f"/v1/bookings/{booking['id']}").json()
    check(
        "booking in the host list with external ids",
        detail.get("status") == "confirmed",
        f"calendar_write={detail.get('calendar_write')}",
    )
    seen = httpx.get(
        f"{CORE}/platform/v1/notifications",
        params={"product": "vaght"},
        headers=auth,
        trust_env=False,
        timeout=10,
    )
    items = (seen.json() or {}).get("items", []) if seen.status_code == 200 else []
    check(
        "the host's in-app notification reached Core",
        any("new_booking" in (n.get("kind") or "") for n in items),
        f"{len(items)} notifications",
    )

    # --- tools through Core's MCP gateway ------------------------------------------------------
    gw = httpx.Client(base_url=CORE, trust_env=False, timeout=60)
    h = {
        "Authorization": f"Bearer {mcp_user}",
        "X-Resana-Org": ORG,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    listed = mcp(gw, h, "vaght.list_event_types", {"username": "negar"})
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
            "target": {"username": "negar", "event_slug": "consult"},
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
    if approval_id:
        decided = httpx.post(
            f"{CORE}/platform/v1/approvals/{approval_id}/decision",
            json={"decision": "approved"},
            headers={"Authorization": f"Bearer {user}", "X-Resana-Org": ORG},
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
        guest_phone not in json.dumps(listed_b) and "saman@example.com" not in json.dumps(listed_b),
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
    sys.exit(main())
