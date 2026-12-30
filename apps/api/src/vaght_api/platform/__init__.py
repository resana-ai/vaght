"""Resana Core Platform API (``/platform/v1``): the only way this product reaches identity,
organisations and authorisation, comms, billing, consent, files, the integrations hub and agents.

``get_platform`` returns the app-wide client: :class:`HttpPlatform` against a running Core,
:class:`FakePlatform` for tests and standalone runs (``VAGHT_PLATFORM_MODE=fake``).
"""

from typing import Any, Protocol

from fastapi import Request

from vaght_api.platform.models import (
    Capabilities,
    Entitlements,
    HubConnection,
    OrgMember,
    OtpChallenge,
    PlatformUser,
    PolicyResult,
)


class Platform(Protocol):
    async def authz_check(self, *, subject: str, relation: str, object: str) -> bool: ...
    async def get_user(self, user_id: str) -> PlatformUser: ...
    async def org_members(self, org_id: str) -> list[OrgMember]: ...
    async def capabilities(self) -> Capabilities: ...
    # one-time codes for a guest's phone (SMS) or e-mail
    async def send_otp(self, *, destination: str, purpose: str, binding: str) -> OtpChallenge: ...
    async def verify_otp(self, *, otp_id: str, code: str) -> bool: ...
    # comms: a transactional text to a phone or an address; returns Core's message id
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
    ) -> str: ...
    async def message_status(self, message_id: str) -> str | None: ...
    # in-app notification to a Resana user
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
    ) -> None: ...
    async def store_file(
        self, *, filename: str, content_type: str, data: bytes, purpose: str, org_id: str | None
    ) -> str: ...
    async def file_url(self, file_id: str, *, ttl_seconds: int = 60) -> str: ...
    async def delete_file(self, file_id: str) -> None: ...
    async def report_dsr_result(
        self, *, dsr_id: str, status: str, export_file_id: str | None = None
    ) -> None: ...
    async def entitlements(self, org_id: str) -> Entitlements: ...
    async def policy_check(
        self,
        *,
        agent: str,
        on_behalf_of: str,
        action: str,
        org_id: str | None,
        run_id: str | None,
        arguments: dict[str, Any],
    ) -> PolicyResult: ...
    async def request_approval(
        self,
        *,
        agent: str,
        on_behalf_of: str,
        action: str,
        summary: str,
        payload: dict[str, Any],
        org_id: str | None,
    ) -> str: ...
    # integrations hub: a person's own connected account (calendar) used on their behalf
    async def hub_connections(
        self, org_id: str, *, user_token: str | None = None
    ) -> list[HubConnection]: ...
    async def hub_connect(
        self,
        *,
        org_id: str,
        user_token: str,
        provider: str,
        scopes: list[str],
        return_to: str | None,
    ) -> dict[str, Any]: ...
    async def hub_disconnect(self, *, org_id: str, user_token: str, connection_id: str) -> None: ...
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
    ) -> dict[str, Any] | None: ...
    # one entry of the organisation's audit trail (Core's hash chain); ids and enums only
    async def audit(
        self,
        *,
        org_id: str | None,
        actor: dict[str, Any],
        action: str,
        subject: str | None,
        meta: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> None: ...
    # a token of this product for another product's scope (e.g. Sohbat live sessions)
    async def service_token(
        self, scope: str = "platform", *, audience: str | None = None
    ) -> str: ...
    async def aclose(self) -> None: ...


def get_platform(request: Request) -> Platform:
    platform: Platform = request.app.state.platform
    return platform


__all__ = ["Platform", "get_platform"]
