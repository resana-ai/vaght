"""Typed payloads of the Core Platform API (/platform/v1) that this product uses."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class OrgRef(BaseModel):
    id: str
    name: str
    role: str | None = None


class PlatformUser(BaseModel):
    id: str
    name: str
    email: str | None = None
    phone: str | None = None
    locale: Literal["fa", "en"] = "fa"
    timezone: str | None = None
    orgs: list[OrgRef] = Field(default_factory=list)


class OrgMember(BaseModel):
    user_id: str
    name: str
    role: str
    email: str | None = None


class OtpChallenge(BaseModel):
    id: str
    expires_at: datetime
    destination_masked: str


class Entitlements(BaseModel):
    plan: str
    limits: dict[str, int] = Field(default_factory=dict)  # -1 = unlimited
    features: list[str] = Field(default_factory=list)

    @field_validator("limits", mode="before")
    @classmethod
    def _unlimited(cls, value: Any) -> Any:
        """Resana Core sends ``null`` for an unlimited allowance; this product uses -1."""
        if isinstance(value, dict):
            return {key: -1 if limit is None else limit for key, limit in value.items()}
        return value

    def limit(self, key: str) -> int:
        return self.limits.get(key, 0)

    def has(self, feature: str) -> bool:
        return feature in self.features


class Capabilities(BaseModel):
    """What this Core can send: the local Core has e-mail but no SMS provider."""

    email: bool = True
    sms: bool = False
    bale: bool = False
    telegram: bool = False


class HubConnection(BaseModel):
    """A service connected in Core's integrations hub (token stays in Core's vault)."""

    id: str
    provider: str
    status: str = "active"
    display_name: str = ""
    user_id: str | None = None
    personal: bool = False
    scope_level: str | None = None


class ActionResult(BaseModel):
    """What a hub action answered: ``None`` from the platform means "not connected"."""

    connection_id: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)


type Channel = Literal["in_app", "email", "sms", "telegram", "bale"]
PolicyDecision = Literal["allow", "approval", "deny"]


class PolicyResult(BaseModel):
    """Core's answer to "may this agent do this now": ``allow`` may come with the id of the
    approval that made it so (an approved action being executed)."""

    decision: PolicyDecision
    approval_id: str | None = None
