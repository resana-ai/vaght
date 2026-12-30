"""HTTP client for the Core Platform API: client-credentials auth, timeouts, bounded retries."""

import json
import re
import time
import uuid
from typing import Any
from urllib.parse import quote

import anyio
import httpx
import structlog

from vaght_api.errors import Problem
from vaght_api.platform.models import (
    Capabilities,
    Entitlements,
    HubConnection,
    OrgMember,
    OtpChallenge,
    PlatformUser,
    PolicyResult,
)
from vaght_api.settings import Settings

log = structlog.get_logger()

_RETRYABLE = {502, 503, 504}

RESANA_CALENDAR = "resana"  # the calendar of Core v2 (events of products + working hours)


def valid_identifier(value: object) -> bool:
    """Only accept a single Core identifier. Use this before any dependent side effect."""
    return (
        isinstance(value, str)
        and value not in {".", ".."}
        and re.fullmatch(r"[a-zA-Z0-9_.:-]+", value) is not None
    )


def _seg(value: str, field: str) -> str:
    """Validate one identifier before constructing a Core request or obtaining a token."""
    if not valid_identifier(value):
        raise Problem(422, "validation-error", f"{field}: invalid identifier")
    return quote(value, safe="")


def _calendar_request(
    action: str, arguments: dict[str, Any], user_id: str | None
) -> tuple[str, dict[str, Any]]:
    """Vaght's calendar actions in the shapes of Core v2's ``/connectors/calendar/*``."""
    if action == "free_busy":
        return (
            "/connectors/calendar/free_busy",
            {
                "user_ids": [user_id] if user_id else [],
                "from": arguments["start"],
                "to": arguments["end"],
                "include_off_hours": False,
            },
        )
    if action == "create_event":
        attendees = [{"email": a, "name": a} for a in arguments.get("attendees") or []]
        location = str(arguments.get("location") or "")
        body: dict[str, Any] = {
            "title": arguments["summary"],
            "description": arguments.get("description") or "",
            "start": arguments["start"],
            "end": arguments["end"],
            "timezone": "UTC",
            "organizer_user_id": user_id,
            "attendee_user_ids": [user_id] if user_id else [],
            "external_attendees": attendees,
            "source_ref": arguments.get("request_id"),
            "send_invites": True,
        }
        if location.startswith(("http://", "https://")):
            body["meeting_url"] = location
        elif location:
            body["location"] = location
        return "/connectors/calendar/create_event", body
    if action == "cancel_event":
        return "/connectors/calendar/cancel_event", {"event_id": arguments["event_id"]}
    raise Problem(501, "not-implemented", f"calendar action {action} is not supported")


def _calendar_result(action: str, answer: dict[str, Any], user_id: str | None) -> dict[str, Any]:
    if action == "free_busy":
        busy = (answer.get("busy") or {}).get(user_id or "", [])
        # Core says whether it is an event, off hours or time off: only start and end are kept
        return {
            "calendars": {
                "primary": {"busy": [{"start": b["start"], "end": b["end"]} for b in busy]}
            }
        }
    if action == "create_event":
        return {"event_id": answer.get("event_id"), "meet_link": None}
    return dict(answer)


def _core_detail(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail)[:300] if detail else None


class HttpPlatform:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._http = httpx.AsyncClient(
            base_url=str(settings.platform_api_url).rstrip("/"),
            timeout=settings.platform_timeout_seconds,
            transport=transport,
            headers={"User-Agent": "vaght-api"},
        )
        self._scoped: dict[str, tuple[str, float]] = {}
        self._token: str | None = None
        self._token_expires = 0.0
        self._lock = anyio.Lock()
        # membership and relation answers change rarely: cache them briefly per pod (handbook §6.5)
        self._authz_cache: dict[tuple[str, str, str], tuple[bool, float]] = {}

    async def service_token(self, scope: str = "platform", *, audience: str | None = None) -> str:
        """A client-credentials token of this product (cached while it is valid). With ``audience``
        it is a short token for another product's API (Core v2: ``audience=<product id>``; that
        product's manifest must accept the scope from this one)."""
        if scope == "platform" and audience is None:
            return await self._service_token()
        cache_key = f"{audience or ''}|{scope}"
        cached = self._scoped.get(cache_key)
        if cached and time.monotonic() < cached[1] - 60:
            return cached[0]
        token_url = self._settings.platform_token_url
        if token_url is None:
            raise Problem(503, "upstream-unavailable", "Resana Core is unavailable")
        data = {"grant_type": "client_credentials", "scope": scope}
        if audience:
            data["audience"] = audience
        try:
            response = await self._http.post(
                str(token_url),
                data=data,
                auth=(
                    self._settings.platform_client_id,
                    self._settings.platform_client_secret.get_secret_value(),
                ),
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise Problem(503, "upstream-unavailable", "Resana Core is unavailable") from exc
        body = response.json()
        self._scoped[cache_key] = (
            str(body["access_token"]),
            time.monotonic() + float(body.get("expires_in", 300)),
        )
        return self._scoped[cache_key][0]

    async def _service_token(self) -> str:
        async with self._lock:
            if self._token and time.monotonic() < self._token_expires - 60:
                return self._token
            token_url = self._settings.platform_token_url
            if token_url is None:
                raise Problem(
                    503, "upstream-unavailable", "Resana Core is unavailable", detail="no token url"
                )
            response = await self._http.post(
                str(token_url),
                data={"grant_type": "client_credentials", "scope": "platform"},
                auth=(
                    self._settings.platform_client_id,
                    self._settings.platform_client_secret.get_secret_value(),
                ),
            )
            response.raise_for_status()
            body = response.json()
            self._token = str(body["access_token"])
            self._token_expires = time.monotonic() + float(body.get("expires_in", 300))
            return self._token

    async def _call(
        self, method: str, path: str, *, idempotent: bool | None = None, **kwargs: Any
    ) -> Any:
        retries = (
            2
            if (idempotent if idempotent is not None else method in {"GET", "PUT", "DELETE"})
            else 0
        )
        extra_headers = kwargs.pop("headers", {})  # kept for every retry
        for attempt in range(retries + 1):
            try:
                headers = {
                    "Authorization": f"Bearer {await self._service_token()}",
                    **extra_headers,
                }
                response = await self._http.request(method, path, headers=headers, **kwargs)
                if response.status_code in _RETRYABLE and attempt < retries:
                    await anyio.sleep(0.2 * 2**attempt)
                    continue
                if response.status_code == 404:
                    raise Problem(404, "not-found", "Not found")
                if response.status_code == 402:  # the plan's quota for SMS or messages is used up
                    raise Problem(402, "quota-exceeded", "The plan's quota is used up")
                response.raise_for_status()
                return response.json() if response.content else None
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if attempt < retries and isinstance(exc, httpx.TransportError):
                    await anyio.sleep(0.2 * 2**attempt)
                    continue
                log.warning("platform_call_failed", path=path, error=type(exc).__name__)
                raise Problem(503, "upstream-unavailable", "Resana Core is unavailable") from exc
        raise AssertionError("unreachable")  # pragma: no cover

    async def authz_check(self, *, subject: str, relation: str, object: str) -> bool:
        key = (subject, relation, object)
        cached = self._authz_cache.get(key)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        body = await self._call(
            "POST",
            "/authz/check",
            idempotent=True,
            json={"subject": subject, "relation": relation, "object": object},
        )
        allowed = bool(body["allowed"])
        self._authz_cache[key] = (allowed, time.monotonic() + self._settings.authz_cache_seconds)
        if len(self._authz_cache) > 10_000:
            self._authz_cache.clear()
        return allowed

    async def get_user(self, user_id: str) -> PlatformUser:
        return PlatformUser.model_validate(
            await self._call("GET", f"/users/{_seg(user_id, 'user_id')}")
        )

    async def org_members(self, org_id: str) -> list[OrgMember]:
        body = await self._call(
            "GET", f"/orgs/{_seg(org_id, 'org_id')}/members", headers={"X-Resana-Org": org_id}
        )
        return [OrgMember.model_validate(m) for m in body["items"]]

    async def capabilities(self) -> Capabilities:
        try:
            body = await self._call("GET", "/capabilities")
        except Problem:
            return Capabilities()
        channels = (body or {}).get("channels", {})
        return Capabilities(
            email=bool(channels.get("email", True)),
            sms=bool(channels.get("sms", False)),
            bale=bool(channels.get("bale", False)),
            telegram=bool(channels.get("telegram", False)),
        )

    async def send_otp(self, *, destination: str, purpose: str, binding: str) -> OtpChallenge:
        channel = "email" if "@" in destination else "sms"
        body = await self._call(
            "POST",
            "/otp",
            json={
                "destination": destination,
                "channel": channel,
                "purpose": purpose,
                "bind_hash": binding,
            },
        )
        return OtpChallenge.model_validate(body)

    async def verify_otp(self, *, otp_id: str, code: str) -> bool:
        body = await self._call(
            "POST", f"/otp/{_seg(otp_id, 'otp_id')}/verify", idempotent=True, json={"code": code}
        )
        return bool(body and body.get("verified"))

    async def send_message(
        self,
        *,
        channel: str,
        to: str,
        body: str,
        subject: str | None = None,
        html: str | None = None,
        locale: str = "fa",
        org_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        # Core v2 requires the key on every message; a call without one is a new message
        headers = {"Idempotency-Key": idempotency_key or uuid.uuid4().hex}
        if org_id:
            headers["X-Resana-Org"] = org_id
        answer = await self._call(
            "POST",
            "/messages",
            idempotent=bool(idempotency_key),
            headers=headers,
            json={
                "channel": channel,
                "to": to,
                "body": body,
                "subject": subject,
                "html": html,
                "locale": locale,
                "transactional": True,
                "retain_recipient": False,
            },
        )
        return str(answer["id"])

    async def message_status(self, message_id: str) -> str | None:
        ref = _seg(message_id, "message_id")
        try:
            body = await self._call("GET", f"/messages/{ref}")
        except Problem:
            return None
        return str(body.get("status")) if body else None

    async def notify_user(
        self,
        *,
        user_id: str,
        org_id: str | None,
        kind: str,
        title: dict[str, str],
        body: dict[str, str],
        link: str | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        await self._call(
            "POST",
            "/notifications",
            headers={
                "Idempotency-Key": idempotency_key or uuid.uuid4().hex,
                **({"X-Resana-Org": org_id} if org_id else {}),
            },
            json={
                "user_ids": [user_id],
                "kind": kind,
                "title": title,
                "body": body,
                "link": link,
                "org_id": org_id,
            },
        )

    async def store_file(
        self, *, filename: str, content_type: str, data: bytes, purpose: str, org_id: str | None
    ) -> str:
        """Upload bytes this service produced (an export, a DSR package) to Core ``files``: Core
        v2 opens an upload ticket (``?for=service`` puts its signed URL on Core's internal address)
        and the bytes go to that URL."""
        created = await self._call(
            "POST",
            "/files",
            params={"for": "service"},
            headers={"X-Resana-Org": org_id} if org_id else {},
            json={
                "filename": filename,
                "content_type": content_type,
                "size": len(data),
                "purpose": purpose[:80],
                "org_id": org_id,
            },
        )
        file_id = str(created.get("file_id") or created["id"])
        try:
            response = await self._http.put(
                str(created["upload_url"]), content=data, headers={"Content-Type": content_type}
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise Problem(503, "upstream-unavailable", "Resana Core is unavailable") from exc
        return file_id

    async def file_url(self, file_id: str, *, ttl_seconds: int = 60) -> str:
        """A signed download link for a person's browser (Core v2 allows 30 s to 24 h)."""
        body = await self._call(
            "GET",
            f"/files/{_seg(file_id, 'file_id')}/url",
            params={"ttl": min(max(ttl_seconds, 30), 86_400), "download": "true"},
        )
        return str(body["url"])

    async def delete_file(self, file_id: str) -> None:
        await self._call("DELETE", f"/files/{_seg(file_id, 'file_id')}")

    async def report_dsr_result(
        self, *, dsr_id: str, status: str, export_file_id: str | None = None
    ) -> None:
        await self._call(
            "POST",
            f"/dsr/{_seg(dsr_id, 'dsr_id')}/result",
            idempotent=True,
            json={"status": status, "export_file_id": export_file_id},
        )

    async def entitlements(self, org_id: str) -> Entitlements:
        return Entitlements.model_validate(
            await self._call("GET", "/entitlements", params={"org_id": org_id})
        )

    async def policy_check(
        self,
        *,
        agent: str,
        on_behalf_of: str,
        action: str,
        org_id: str | None,
        run_id: str | None,
        arguments: dict[str, Any],
    ) -> PolicyResult:
        product, _, tool = action.rpartition(".")
        body = await self._call(
            "POST",
            "/policies/check",
            idempotent=True,
            headers={"X-Resana-Org": org_id} if org_id else {},
            json={
                "agent": agent,
                "subject": on_behalf_of,
                "action": action,
                "product": product or "vaght",
                "tool": tool,
                "org_id": org_id,
                "run_id": run_id,
                "arguments": arguments,
            },
        )
        return PolicyResult(decision=body["decision"], approval_id=body.get("approval_id"))

    async def request_approval(
        self,
        *,
        agent: str,
        on_behalf_of: str,
        action: str,
        summary: str,
        payload: dict[str, Any],
        org_id: str | None,
    ) -> str:
        product, _, tool = action.rpartition(".")
        body = await self._call(
            "POST",
            "/approvals",
            headers={"X-Resana-Org": org_id} if org_id else {},
            json={
                "agent": agent,
                "subject": on_behalf_of,
                "on_behalf_of": on_behalf_of,
                "action": action,
                "product": product or "vaght",
                "tool": tool,
                "tool_class": "outward",
                "kind": "booking",
                "title": f"vaght.{tool}",
                "summary": summary,
                "payload": payload,
                "org_id": org_id,
            },
        )
        return str(body["id"])

    async def audit(
        self,
        *,
        org_id: str | None,
        actor: dict[str, Any],
        action: str,
        subject: str | None,
        meta: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> None:
        headers = {"X-Resana-Org": org_id} if org_id else {}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        await self._call(
            "POST",
            "/audit/events",
            idempotent=bool(idempotency_key),
            headers=headers,
            json={"actor": actor, "action": action, "subject": subject, "meta": meta},
        )

    # --- calendars --------------------------------------------------------------------------
    async def _calendar_call(
        self, method: str, path: str, **kwargs: Any
    ) -> tuple[int, dict[str, Any]]:
        """Read a bounded response. Never log a provider body or chain a decoding exception."""
        async with self._http.stream(method, path, **kwargs) as response:
            if response.status_code == 204 or not response.is_success:
                return response.status_code, {}
            raw = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16_384):
                if len(raw) + len(chunk) > 1_048_576:
                    raise Problem(503, "upstream-unavailable", "Calendar response too large")
                raw.extend(chunk)
            try:
                data = json.loads(raw)
            except ValueError, RecursionError:
                data = None
            if not isinstance(data, dict):
                raise Problem(503, "upstream-unavailable", "Invalid calendar response")
            return response.status_code, data

    async def _user_connection(
        self, method: str, path: str, *, org_id: str, user_token: str, **kwargs: Any
    ) -> dict[str, Any]:
        """Manage only this person's account. Never substitute a product service token."""
        if not user_token or not org_id:
            raise Problem(403, "forbidden", "A signed-in organization member is required")
        try:
            status, data = await self._calendar_call(
                method,
                path,
                headers={"Authorization": f"Bearer {user_token}", "X-Resana-Org": org_id},
                **kwargs,
            )
        except httpx.HTTPError, ValueError:
            raise Problem(503, "upstream-unavailable", "Calendar connection unavailable") from None
        if method == "DELETE" and status in (204, 404):
            return {}
        if status in (401, 403, 409, 422):
            raise Problem(status, "calendar-authorization", "Core refused the connection")
        if method == "DELETE" or not 200 <= status < 300:
            raise Problem(503, "upstream-unavailable", "Calendar connection unavailable")
        return data

    async def hub_connections(
        self, org_id: str, *, user_token: str | None = None
    ) -> list[HubConnection]:
        """Resana and this caller's connected Google calendars. Tokens stay in Core."""
        items = [
            HubConnection(
                id=f"resana:{org_id}",
                provider=RESANA_CALENDAR,
                status="active",
                display_name="Resana",
                personal=True,
            )
        ]
        if user_token and self._settings.google_calendar:
            result = await self._user_connection(
                "GET",
                "/connections",
                org_id=org_id,
                user_token=user_token,
                params={"kind": "google_calendar"},
            )
            rows = result.get("items")
            if not isinstance(rows, list):
                raise Problem(503, "upstream-unavailable", "Invalid connections response")
            try:
                items.extend(HubConnection.model_validate(row) for row in rows)
            except ValueError:
                raise Problem(503, "upstream-unavailable", "Invalid connections response") from None
        return items

    async def hub_connect(
        self,
        *,
        org_id: str,
        user_token: str,
        provider: str,
        scopes: list[str],
        return_to: str | None,
    ) -> dict[str, Any]:
        """Start a human OAuth grant in Core, returning no provider credentials to the product."""
        if provider == RESANA_CALENDAR:
            return {"id": f"resana:{org_id}", "provider": provider, "status": "active"}
        if provider == "google" and self._settings.google_calendar:
            result = await self._user_connection(
                "POST",
                "/connections",
                org_id=org_id,
                user_token=user_token,
                json={
                    "kind": "google_calendar",
                    "provider": provider,
                    "scopes": scopes,
                    "return_to": return_to,
                },
            )
            cid = result.get("id")
            if not isinstance(cid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", cid):
                raise Problem(503, "upstream-unavailable", "Invalid calendar connection")
            authorize = (
                f"{str(self._settings.oidc_issuer).rstrip('/')}/calendar/google/connect/{cid}"
            )
            if result.get("authorize_url") != authorize or result.get("status") != "pending":
                raise Problem(503, "upstream-unavailable", "Invalid calendar authorization URL")
            return {"id": cid, "authorize_url": authorize, "status": "pending"}
        raise Problem(409, "integration-unavailable", "This calendar cannot be connected")

    async def hub_disconnect(self, *, org_id: str, user_token: str, connection_id: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", connection_id):
            raise Problem(409, "invalid-transition", "Invalid connection")
        await self._user_connection(
            "DELETE",
            f"/connections/{_seg(connection_id, 'connection_id')}",
            org_id=org_id,
            user_token=user_token,
        )

    async def hub_action(
        self,
        *,
        org_id: str,
        provider: str,
        action: str,
        arguments: dict[str, Any],
        user_id: str | None = None,
        connection_id: str | None = None,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any] | None:
        """One action of a person's calendar, run on their behalf. ``None`` when there is no such
        calendar (nothing to do and nothing went wrong); anything else that fails is a 503."""
        if provider == "google" and self._settings.google_calendar:
            if not user_id or not connection_id:
                return None
            if action not in ("free_busy", "create_event", "cancel_event"):
                raise Problem(501, "not-implemented", "Unsupported calendar action")
            if action != "free_busy" and not idempotency_key:
                raise Problem(422, "validation-error", "A stable calendar write key is required")
            path = f"/connectors/google/{action}"
            # Google invitations are disabled. Keep private guest addresses in Vaght.
            body = {k: v for k, v in arguments.items() if k != "attendees"}
            if action == "free_busy":
                body = {"start": arguments["start"], "end": arguments["end"]}
            body.update(connection_id=connection_id, user_id=user_id, calendar_id="primary")
        elif provider == "zoom":
            # Always allow cleanup of previously provisioned meetings after flag changes.
            if not user_id or (
                action != "cancel_meeting" and not self._settings.zoom_managed_enabled
            ):
                return None
            if action not in {"availability", "create_meeting", "cancel_meeting"}:
                raise Problem(501, "not-implemented", "Unsupported meeting action")
            if action != "availability" and not idempotency_key:
                raise Problem(422, "validation-error", "A stable Zoom write key is required")
            path = f"/connectors/zoom/{action}"
            body = {"user_id": user_id}
            if action == "create_meeting":
                body.update({k: arguments[k] for k in ("request_id", "start", "end")})
            elif action == "cancel_meeting":
                body["request_id"] = arguments["request_id"]
                if arguments.get("meeting_id"):
                    body["meeting_id"] = arguments["meeting_id"]
        elif provider == RESANA_CALENDAR:
            path, body = _calendar_request(action, arguments, user_id)
        else:
            return None
        try:
            headers = {
                "Authorization": f"Bearer {await self._service_token()}",
                "X-Resana-Org": org_id,
            }
            if idempotency_key:
                headers["Idempotency-Key"] = idempotency_key
            status, answer = await self._calendar_call(
                "POST",
                path,
                json=body,
                headers=headers,
                timeout=timeout or self._settings.platform_timeout_seconds,
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("calendar_action_unreachable", action=action, error=type(exc).__name__)
            raise Problem(503, "upstream-unavailable", "Resana Core is unavailable") from None
        if status == 404 or (status == 409 and provider == RESANA_CALENDAR):
            return None
        if not 200 <= status < 300:
            log.warning("calendar_action_refused", action=action, status=status)
            raise Problem(503, "upstream-unavailable", "The calendar is unavailable")
        if provider == "zoom":
            return answer
        if provider == "google":
            if action == "cancel_event" and answer.get("cancelled") is not True:
                raise Problem(503, "upstream-unavailable", "Unconfirmed calendar cancellation")
            return answer
        try:
            return _calendar_result(action, answer, user_id)
        except KeyError, TypeError, ValueError:
            raise Problem(503, "upstream-unavailable", "Invalid calendar response") from None

    async def aclose(self) -> None:
        await self._http.aclose()
