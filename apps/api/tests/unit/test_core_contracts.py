"""Core client contracts using only a local in-memory transport and synthetic records."""

import httpx
import pytest

from vaght_api.errors import Problem

from .test_platform_http import ORG, USER, body, platform

pytestmark = pytest.mark.anyio
SLOT = {"start": "2026-10-03T09:00:00Z", "end": "2026-10-03T10:00:00Z"}
LINK = {"org_id": ORG, "user_token": "test-member"}
ACCOUNT = {"id": "con_work", "provider": "google", "status": "active"}


@pytest.mark.parametrize("route", ["email", "sms"])
async def test_contact_challenge_and_status_are_purpose_bound_and_delivered_separately(route):
    contact = "candidate@example.invalid" if route == "email" else "+12025550142"

    def core(request):
        if request.url.path.endswith("/otp"):
            assert body(request) == {
                "destination": contact,
                "channel": route,
                "purpose": "guest",
                "bind_hash": "booking",
            }
            return httpx.Response(
                201,
                json={
                    "id": "otp_local",
                    "expires_at": "2026-10-03T11:00:00Z",
                    "destination_masked": "•••",
                },
            )
        if request.url.path.endswith("/verify"):
            return httpx.Response(200, json={"verified": body(request)["code"] == "123456"})
        if request.url.path.endswith("/messages/msg_pending"):
            return httpx.Response(200, json={"status": "queued"})
        return httpx.Response(404)

    api, seen = platform(core)
    try:
        result = await api.send_otp(destination=contact, purpose="guest", binding="booking")
        assert result.id == "otp_local"
        assert result.destination_masked == "•••"
        assert not await api.verify_otp(otp_id=result.id, code="654321")
        assert await api.verify_otp(otp_id=result.id, code="123456")
        assert await api.message_status("msg_pending") == "queued"
        assert await api.message_status("msg_missing") is None
        assert all(contact not in str(req.url) for req in seen)
    finally:
        await api.aclose()


async def test_core_workspace_plan_members_channels_and_export_receipt():
    def core(request):
        path = request.url.path
        if path.endswith("/entitlements"):
            assert request.url.params["org_id"] == ORG
            return httpx.Response(200, json={"plan": "team", "limits": {"calendars": None}})
        if path.endswith("/members"):
            assert request.headers["X-Resana-Org"] == ORG
            return httpx.Response(
                200, json={"items": [{"user_id": USER, "name": "Sky", "role": "member"}]}
            )
        if path.endswith("/capabilities"):
            return httpx.Response(
                200,
                json={"channels": {"sms": True, "telegram": True, "bale": False, "email": False}},
            )
        if path.endswith("/dsr/dsrr_personal/result"):
            assert body(request) == {"status": "completed", "export_file_id": "fil_local"}
            return httpx.Response(204)
        assert request.method == "DELETE"
        assert path.endswith("/files/fil_local")
        return httpx.Response(204)

    api, _ = platform(core)
    try:
        assert (await api.entitlements(ORG)).limit("calendars") == -1
        [member] = await api.org_members(ORG)
        assert member.user_id == USER
        capabilities = await api.capabilities()
        assert capabilities.sms and capabilities.telegram
        assert not capabilities.bale and not capabilities.email
        await api.report_dsr_result(
            dsr_id="dsrr_personal", status="completed", export_file_id="fil_local"
        )
        await api.delete_file("fil_local")
    finally:
        await api.aclose()


async def test_missing_capabilities_conservatively_leave_optional_destinations_off():
    api, _ = platform(lambda request: httpx.Response(404))
    try:
        features = await api.capabilities()
        assert not any((features.telegram, features.bale, features.sms))
    finally:
        await api.aclose()


async def test_alternate_calendar_account_is_scoped_to_signed_in_user():
    def core(request):
        assert request.headers["X-Resana-Org"] == ORG
        if request.method == "GET":
            assert request.url.params["kind"] == "google_calendar"
            return httpx.Response(200, json={"items": [ACCOUNT]})
        if request.method == "DELETE":
            assert request.url.path.endswith("/connections/con_work")
            return httpx.Response(204)
        assert body(request) == {
            "kind": "google_calendar",
            "provider": "google",
            "scopes": ["read"],
            "return_to": "/calendar",
        }
        return httpx.Response(
            200, json={"id": "con_work", "status": "pending", "authorize_url": authorize}
        )

    api, seen = platform(core)
    api._settings.google_calendar = True
    authorize = f"{str(api._settings.oidc_issuer).rstrip('/')}/calendar/google/connect/con_work"
    try:
        assert len(await api.hub_connections(ORG)) == 1
        assert not seen
        linked = await api.hub_connections(**LINK)
        assert [c.provider for c in linked] == ["resana", "google"]
        started = await api.hub_connect(
            **LINK, provider="google", scopes=["read"], return_to="/calendar"
        )
        assert started["authorize_url"] == authorize
        await api.hub_disconnect(**LINK, connection_id=ACCOUNT["id"])
        assert [req.method for req in seen] == ["GET", "POST", "DELETE"]
    finally:
        await api.aclose()


@pytest.mark.parametrize(
    ("status", "answer", "expected"),
    [
        (403, {}, 403),
        (422, {}, 422),
        (503, {}, 503),
        (200, {"items": None}, 503),
        (200, {"items": [{}]}, 503),
        (200, [], 503),
    ],
)
async def test_calendar_list_failure_never_looks_like_an_empty_account(status, answer, expected):
    api, _ = platform(lambda request: httpx.Response(status, json=answer))
    api._settings.google_calendar = True
    try:
        with pytest.raises(Problem) as rejected:
            await api.hub_connections(**LINK)
        assert rejected.value.status == expected
    finally:
        await api.aclose()


@pytest.mark.parametrize("provider", ["google", "zoom"])
async def test_external_calendar_actions_are_minimal_and_confirmed(provider):
    replies = []

    def core(request):
        replies.append(body(request))
        return httpx.Response(200, json={"cancelled": len(replies) > 2})

    api, _ = platform(core)
    api._settings.google_calendar = True
    api._settings.zoom_managed_enabled = True
    common = {"provider": provider, "org_id": ORG, "connection_id": "con_work", "user_id": USER}
    details = {
        **SLOT,
        "summary": "Panel",
        "request_id": "req_panel",
        "attendees": ["person@example.invalid"],
    }
    create = "create_event" if provider == "google" else "create_meeting"
    cancel = "cancel_event" if provider == "google" else "cancel_meeting"
    try:
        with pytest.raises(Problem) as absent:
            await api.hub_action(**common, action=create, arguments=details)
        assert absent.value.status == 422
        read = "free_busy" if provider == "google" else "availability"
        await api.hub_action(**common, action=read, arguments=details)
        assert "attendees" not in replies[-1]
        assert "summary" not in replies[-1]
        await api.hub_action(
            **common, action=create, arguments=details, idempotency_key="create-panel"
        )
        assert "attendees" not in replies[-1]
        assert replies[-1]["request_id"] == "req_panel"
        # Cleanup of a previously provisioned Zoom meeting remains possible when disabled.
        api._settings.zoom_managed_enabled = False
        args = (
            {"meeting_id": "meeting", "request_id": "req_panel"}
            if provider == "zoom"
            else {"event_id": "entry"}
        )
        result = await api.hub_action(
            **common, action=cancel, arguments=args, idempotency_key="cancel-panel"
        )
        assert result == {"cancelled": True}
        assert not any("person@example.invalid" in str(row) for row in replies)
    finally:
        await api.aclose()


async def test_empty_calendar_cancellation_confirmation_is_retryable():
    api, _ = platform(lambda request: httpx.Response(200, json={"cancelled": False}))
    api._settings.google_calendar = True
    try:
        with pytest.raises(Problem) as refused:
            await api.hub_action(
                provider="google",
                org_id=ORG,
                connection_id="con_work",
                user_id=USER,
                action="cancel_event",
                arguments={"event_id": "event"},
                idempotency_key="cancel-event",
            )
        assert refused.value.status == 503
    finally:
        await api.aclose()
