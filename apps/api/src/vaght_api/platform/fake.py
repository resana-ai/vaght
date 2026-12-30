"""An in-process Resana Core for tests and standalone runs (``VAGHT_PLATFORM_MODE=fake``).

It records what a real Core would have been asked to do (messages, notifications, usage, approvals,
calendar events) so tests can assert on it, and its ``google`` connector keeps a small in-memory
calendar per user, which tests and the demo can fill with busy time.
"""

import itertools
from datetime import datetime
from typing import Any

from vaght_api.errors import Problem
from vaght_api.platform.models import (
    Capabilities,
    Entitlements,
    HubConnection,
    OrgMember,
    OtpChallenge,
    PlatformUser,
    PolicyDecision,
    PolicyResult,
)
from vaght_api.platform.personas import ENTITLEMENTS, INCLUDES, MEMBERS, NAMES, ROLES


class FakePlatform:
    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self.roles = {org: dict(people) for org, people in ROLES.items()}
        self.relations: set[tuple[str, str, str]] = set()
        self.messages: list[dict[str, Any]] = []
        self.failing_channels: set[str] = set()
        self.notifications: list[dict[str, Any]] = []
        self._notification_keys: set[str] = set()
        self.usage: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.grants: dict[str, dict[str, Any]] = {}
        self.dsr_results: list[dict[str, Any]] = []
        self.files: dict[str, bytes] = {}
        self.otps: dict[str, dict[str, Any]] = {}
        self.otp_code = "12345"
        self.policy: PolicyDecision = "allow"
        self.policy_calls: list[dict[str, Any]] = []
        self.caps = Capabilities(email=True, sms=True, bale=True, telegram=True)
        self.entitlement_by_org = dict(ENTITLEMENTS)
        self.members = {org: list(items) for org, items in MEMBERS.items()}
        # the "google" connector: {user_id: {"busy": [(start, end)], "events": {id: payload}}}
        self.calendars: dict[str, dict[str, Any]] = {}
        self.hub_calls: list[dict[str, Any]] = []
        self.audits: list[dict[str, Any]] = []
        self.hub_down = False
        self.connect_url = "https://accounts.example/o/oauth2/auth?fake=1"

    def _id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._ids):06d}"

    # --- authorisation and people -------------------------------------------------------------
    async def authz_check(self, *, subject: str, relation: str, object: str) -> bool:
        if (subject, relation, object) in self.relations:
            return True
        org = object.removeprefix("org:")
        role = self.roles.get(org, {}).get(subject.removeprefix("user:"))
        return role is not None and role in INCLUDES.get(relation, {relation})

    async def get_user(self, user_id: str) -> PlatformUser:
        if user_id not in NAMES:
            raise Problem(404, "not-found", "Not found")
        return PlatformUser(
            id=user_id, name=NAMES[user_id], email=f"{user_id[4:9].lower()}@example.ir"
        )

    async def org_members(self, org_id: str) -> list[OrgMember]:
        return list(self.members.get(org_id, []))

    async def capabilities(self) -> Capabilities:
        return self.caps

    # --- codes and messages -------------------------------------------------------------------
    async def send_otp(self, *, destination: str, purpose: str, binding: str) -> OtpChallenge:
        otp_id = self._id("otp")
        self.otps[otp_id] = {"destination": destination, "attempts": 0}
        return OtpChallenge(
            id=otp_id,
            expires_at=datetime.fromisoformat("2999-01-01T00:00:00+00:00"),
            destination_masked=destination[:4] + "•••" + destination[-2:],
        )

    async def verify_otp(self, *, otp_id: str, code: str) -> bool:
        record = self.otps.get(otp_id)
        if record is None:
            return False
        record["attempts"] += 1
        return code == self.otp_code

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
        if channel in self.failing_channels:
            raise Problem(503, "upstream-unavailable", "Resana Core is unavailable")
        for known in self.messages:
            if idempotency_key and known["idempotency_key"] == idempotency_key:
                return str(known["id"])
        message = {
            "id": self._id("msg"),
            "channel": channel,
            "to": to,
            "body": body,
            "subject": subject,
            "html": html,
            "locale": locale,
            "org_id": org_id,
            "idempotency_key": idempotency_key,
        }
        self.messages.append(message)
        return str(message["id"])

    async def message_status(self, message_id: str) -> str | None:
        return "sent" if any(m["id"] == message_id for m in self.messages) else None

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
        if idempotency_key:
            if idempotency_key in self._notification_keys:
                return
            self._notification_keys.add(idempotency_key)
        self.notifications.append(
            {
                "user_id": user_id,
                "org_id": org_id,
                "kind": kind,
                "title": title,
                "body": body,
                "link": link,
            }
        )

    # --- files, consent, billing, agents ------------------------------------------------------
    async def store_file(
        self, *, filename: str, content_type: str, data: bytes, purpose: str, org_id: str | None
    ) -> str:
        file_id = self._id("fil")
        self.files[file_id] = data
        return file_id

    async def file_url(self, file_id: str, *, ttl_seconds: int = 60) -> str:
        return f"https://files.example/{file_id}?ttl={ttl_seconds}"

    async def delete_file(self, file_id: str) -> None:
        self.files.pop(file_id, None)

    async def report_dsr_result(
        self, *, dsr_id: str, status: str, export_file_id: str | None = None
    ) -> None:
        self.dsr_results.append({"dsr_id": dsr_id, "status": status, "file": export_file_id})

    async def entitlements(self, org_id: str) -> Entitlements:
        return self.entitlement_by_org.get(
            org_id,
            Entitlements(
                plan="vaght-free",
                limits={"event_types": 1, "calendars": 1, "sms_monthly": 0, "pools": 0},
            ),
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
        self.policy_calls.append({"action": action, "run_id": run_id, "arguments": arguments})
        return PolicyResult(
            decision=self.policy, approval_id="apr_fake" if self.policy == "allow" else None
        )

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
        approval = {
            "id": self._id("apr"),
            "agent": agent,
            "action": action,
            "summary": summary,
            "payload": payload,
        }
        self.approvals.append(approval)
        return str(approval["id"])

    # --- integrations hub ---------------------------------------------------------------------
    def connect_calendar(self, user_id: str) -> None:
        self.calendars.setdefault(
            user_id, {"busy": [], "events": {}, "connection": self._id("con")}
        )

    def add_busy(self, user_id: str, start: datetime, end: datetime) -> None:
        self.connect_calendar(user_id)
        self.calendars[user_id]["busy"].append((start, end))

    async def hub_connections(
        self, org_id: str, *, user_token: str | None = None
    ) -> list[HubConnection]:
        return [
            HubConnection(
                id=c["connection"], provider="google", display_name=u, user_id=u, personal=True
            )
            for u, c in self.calendars.items()
        ]

    async def hub_connect(
        self,
        *,
        org_id: str,
        user_token: str,
        provider: str,
        scopes: list[str],
        return_to: str | None,
    ) -> dict[str, Any]:
        return {"id": self._id("con"), "provider": provider, "authorize_url": self.connect_url}

    async def hub_disconnect(self, *, org_id: str, user_token: str, connection_id: str) -> None:
        for user, calendar in self.calendars.copy().items():
            if calendar["connection"] == connection_id:
                del self.calendars[user]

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
        self.hub_calls.append(
            {"provider": provider, "action": action, "args": arguments, "user_id": user_id}
        )
        if self.hub_down:
            raise Problem(503, "upstream-unavailable", "The calendar provider is unavailable")
        if provider != "google" or user_id not in self.calendars:
            return None
        calendar = self.calendars[user_id]
        if action == "free_busy":
            lo, hi = arguments["start"], arguments["end"]
            busy = [
                {"start": s.isoformat(), "end": e.isoformat()}
                for s, e in calendar["busy"]
                if s.isoformat() < hi and e.isoformat() > lo
            ]
            return {"calendars": {"primary": {"busy": busy, "errors": []}}}
        if action == "create_event":
            event_id = idempotency_key or self._id("evx")
            calendar["events"][event_id] = arguments
            calendar["busy"].append(
                (
                    datetime.fromisoformat(arguments["start"]),
                    datetime.fromisoformat(arguments["end"]),
                )
            )
            return {
                "event_id": event_id,
                "html_link": "",
                "meet_link": "https://meet.example/abc-defg" if arguments.get("meet") else None,
                "status": "confirmed",
            }
        if action == "cancel_event":
            calendar["events"].pop(arguments.get("event_id", ""), None)
            return {"cancelled": True}
        return None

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
        self.audits.append(
            {"org_id": org_id, "actor": actor, "action": action, "subject": subject, "meta": meta}
        )

    async def service_token(self, scope: str = "platform", *, audience: str | None = None) -> str:
        return f"fake-token-for-{scope}"

    async def aclose(self) -> None:
        return None
