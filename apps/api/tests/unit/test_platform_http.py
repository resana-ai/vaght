"""``HttpPlatform`` against Core v2's real request and answer shapes (no network: a mock transport)."""

import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from vaght_api.errors import Problem
from vaght_api.platform.http import HttpPlatform
from vaght_api.settings import Settings

pytestmark = pytest.mark.anyio

ORG = "org_06H887JC6XSD1FSMZQ6DEA9HM8"
USER = "usr_06H887GB9SV23BNM927BEMXAXG"
Handler = Callable[[httpx.Request], httpx.Response]


def platform(handler: Handler) -> tuple[HttpPlatform, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return handler(request)

    settings = Settings(
        platform_api_url="http://core.test/platform/v1",
        platform_token_url="http://core.test/oauth/token",
        platform_client_secret="vaght-api-dev-secret",
    )
    return HttpPlatform(settings, httpx.MockTransport(route)), seen


def body(request: httpx.Request) -> dict[str, object]:
    return json.loads(request.content or b"{}")


async def test_authz_check_asks_core_about_the_org_object() -> None:
    p, seen = platform(lambda r: httpx.Response(200, json={"allowed": True, "role": "admin"}))
    assert await p.authz_check(subject=f"user:{USER}", relation="admin", object=f"org:{ORG}")
    call = seen[-1]
    assert call.url.path == "/platform/v1/authz/check"
    assert body(call) == {"subject": f"user:{USER}", "relation": "admin", "object": f"org:{ORG}"}
    assert call.headers["authorization"] == "Bearer tok"


async def test_a_file_goes_through_an_upload_ticket_for_the_service() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/platform/v1/files":
            assert request.url.params["for"] == "service"
            assert body(request)["filename"] == "bookings.csv"
            return httpx.Response(
                201,
                json={
                    "id": "file_1",
                    "file_id": "file_1",
                    "upload_url": "http://core.internal/platform/v1/files/file_1/content?exp=1&sig=x",
                },
            )
        assert request.method == "PUT"
        assert request.content == b"a,b\n"
        return httpx.Response(204)

    p, seen = platform(handler)
    file_id = await p.store_file(
        filename="bookings.csv",
        content_type="text/csv",
        data=b"a,b\n",
        purpose="export",
        org_id=ORG,
    )
    assert file_id == "file_1"
    assert seen[-1].url.host == "core.internal"  # the signed URL, not the API base
    assert "authorization" not in seen[-1].headers  # a signed link needs no token


async def test_file_links_ask_for_a_download_within_core_limits() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["ttl"] == "86400"  # a week is more than Core allows
        assert request.url.params["download"] == "true"
        return httpx.Response(200, json={"url": "http://core.localhost:8080/f?sig=1", "ttl": 86400})

    p, _ = platform(handler)
    assert (await p.file_url("file_1", ttl_seconds=7 * 86400)).startswith("http://core.localhost")


async def test_a_message_names_the_org_and_keeps_its_key() -> None:
    p, seen = platform(lambda r: httpx.Response(202, json={"id": "msg_1", "status": "queued"}))
    message_id = await p.send_message(
        channel="sms", to="+989351112233", body="x", org_id=ORG, idempotency_key="vaght:rem_1:sms"
    )
    assert message_id == "msg_1"
    call = seen[-1]
    assert call.headers["x-resana-org"] == ORG
    assert call.headers["idempotency-key"] == "vaght:rem_1:sms"
    assert body(call)["channel"] == "sms"


async def test_a_used_up_sms_quota_is_a_402_problem_so_the_next_channel_is_tried() -> None:
    p, _ = platform(lambda r: httpx.Response(402, json={"code": "CORE_QUOTA_EXCEEDED"}))
    with pytest.raises(Problem) as caught:
        await p.send_message(channel="sms", to="+989351112233", body="x", org_id=ORG)
    assert caught.value.slug == "quota-exceeded"


async def test_policy_check_and_approval_use_the_manifest_tool_names() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/policies/check"):
            return httpx.Response(200, json={"decision": "approval", "reason": "ask"})
        return httpx.Response(201, json={"id": "apr_1"})

    p, seen = platform(handler)
    decision = await p.policy_check(
        agent="jooya",
        on_behalf_of=USER,
        action="vaght.create_booking",
        org_id=ORG,
        run_id="run_1",
        arguments={"start": "x"},
    )
    assert decision.decision == "approval"
    assert body(seen[-1])["tool"] == "create_booking"
    assert body(seen[-1])["product"] == "vaght"
    assert body(seen[-1])["run_id"] == "run_1"
    assert body(seen[-1])["arguments"] == {"start": "x"} and "payload" not in body(seen[-1])
    approval = await p.request_approval(
        agent="jooya",
        on_behalf_of=USER,
        action="vaght.create_booking",
        summary="x",
        payload={"start": "x"},
        org_id=ORG,
    )
    assert approval == "apr_1"
    assert body(seen[-1])["tool_class"] == "outward"
    assert body(seen[-1])["payload"] == {"start": "x"} and body(seen[-1])["summary"] == "x"
    assert "run_id" not in body(seen[-1])  # with one, Core leaves no pass after the yes


async def test_a_service_token_for_another_product_names_its_audience() -> None:
    p, seen = platform(lambda r: httpx.Response(200))
    await p.service_token("sohbat.bookings:write", audience="sohbat")
    token_call = next(r for r in seen if r.url.path == "/oauth/token")
    assert b"audience=sohbat" in token_call.content
    assert b"scope=sohbat.bookings%3Awrite" in token_call.content


async def test_the_resana_calendar_free_busy_keeps_only_start_and_end() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/platform/v1/connectors/calendar/free_busy"
        assert request.headers["x-resana-org"] == ORG
        assert body(request)["user_ids"] == [USER]
        return httpx.Response(
            200,
            json={
                "busy": {
                    USER: [
                        {
                            "start": "2026-10-03T06:00:00+00:00",
                            "end": "2026-10-03T07:00:00+00:00",
                            "kind": "event",
                        }
                    ]
                }
            },
        )

    p, _ = platform(handler)
    now = datetime(2026, 10, 1, tzinfo=UTC)
    result = await p.hub_action(
        org_id=ORG,
        provider="resana",
        action="free_busy",
        arguments={"start": now.isoformat(), "end": now.isoformat(), "calendars": ["x"]},
        user_id=USER,
    )
    assert result == {
        "calendars": {
            "primary": {
                "busy": [{"start": "2026-10-03T06:00:00+00:00", "end": "2026-10-03T07:00:00+00:00"}]
            }
        }
    }


async def test_the_resana_calendar_writes_and_cancels_events_by_booking_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/create_event"):
            sent = body(request)
            assert sent["source_ref"] == "bkg_1"  # Core dedupes by it: a retry never doubles
            assert sent["meeting_url"] == "https://meet.example/negar"
            assert sent["attendee_user_ids"] == [USER]
            return httpx.Response(
                200, json={"event_id": "cal_1", "uid": "u", "status": "confirmed"}
            )
        assert body(request) == {"event_id": "cal_1"}
        return httpx.Response(200, json={"cancelled": True})

    p, _ = platform(handler)
    created = await p.hub_action(
        org_id=ORG,
        provider="resana",
        action="create_event",
        arguments={
            "summary": "مشاوره — سامان",
            "start": "2026-10-03T06:00:00+00:00",
            "end": "2026-10-03T07:00:00+00:00",
            "location": "https://meet.example/negar",
            "attendees": [],
            "request_id": "bkg_1",
        },
        user_id=USER,
        idempotency_key="bkg_1",
    )
    assert created == {"event_id": "cal_1", "meet_link": None}
    cancelled = await p.hub_action(
        org_id=ORG,
        provider="resana",
        action="cancel_event",
        arguments={"event_id": "cal_1"},
        user_id=USER,
    )
    assert cancelled == {"cancelled": True}


async def test_a_provider_core_does_not_have_is_not_connected_and_a_refusal_is_a_503() -> None:
    p, _ = platform(lambda r: httpx.Response(500))
    assert (
        await p.hub_action(org_id=ORG, provider="google", action="free_busy", arguments={}) is None
    )
    with pytest.raises(Problem) as caught:
        await p.hub_action(
            org_id=ORG,
            provider="resana",
            action="free_busy",
            arguments={"start": "2026-10-01T00:00:00Z", "end": "2026-10-02T00:00:00Z"},
            user_id=USER,
        )
    assert caught.value.status == 503


async def test_audit_entries_carry_the_event_id_as_their_key() -> None:
    p, seen = platform(lambda r: httpx.Response(202, json={}))
    await p.audit(
        org_id=ORG,
        actor={"user_id": USER, "agent": None},
        action="booking.created",
        subject="bkg_1",
        meta={"source": "page"},
        idempotency_key="evt_1",
    )
    call = seen[-1]
    assert call.url.path == "/platform/v1/audit/events"
    assert call.headers["idempotency-key"] == "evt_1"
    assert body(call)["action"] == "booking.created"


async def test_notifications_and_messages_always_carry_an_idempotency_key() -> None:
    """Core v2 answers 422 to either without the header."""
    p, seen = platform(lambda r: httpx.Response(202, json={"id": "x"}))
    await p.notify_user(
        user_id=USER,
        org_id=ORG,
        kind="booking_created",
        title={"fa": "a", "en": "a"},
        body={"fa": "b", "en": "b"},
    )
    assert seen[-1].headers["idempotency-key"]
    assert seen[-1].headers["x-resana-org"] == ORG
    await p.send_message(channel="email", to="a@example.com", body="x")
    assert seen[-1].headers["idempotency-key"]


async def test_an_id_never_leads_to_another_address_of_core() -> None:
    client, seen = platform(
        lambda _: httpx.Response(200, json={"id": "read:2026.a-b", "name": "Sam"})
    )
    for value in (
        "",
        ".",
        "..",
        "../",
        "%2e%2e%2f",
        "a/b",
        "a?b",
        "a#b",
        "a b",
        "a\nb",
        "۱۲",
        "{id}",
    ):
        with pytest.raises(Problem):
            await client.get_user(value)
        with pytest.raises(Problem):
            await client.org_members(value)
        with pytest.raises(Problem):
            await client.verify_otp(otp_id=value, code="example")
        with pytest.raises(Problem):
            await client.file_url(value)
        with pytest.raises(Problem):
            await client.delete_file(value)
        with pytest.raises(Problem):
            await client.report_dsr_result(dsr_id=value, status="done")
        with pytest.raises(Problem):
            await client.message_status(value)
        with pytest.raises(Problem):
            await client.hub_disconnect(org_id="org_one", user_token="example", connection_id=value)
    assert seen == []
    await client.get_user("read:2026.a-b")
    asked = [r.url.raw_path for r in seen if not r.url.path.endswith("/token")]
    assert asked == [b"/platform/v1/users/read%3A2026.a-b"]
