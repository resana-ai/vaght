"""Request and response shapes of the public (no sign-in) API."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GuestIn(Strict):
    name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=200)
    time_zone: str = Field(default="Asia/Tehran", max_length=64)
    locale: Literal["fa", "en"] = "fa"
    calendar: Literal["jalali", "gregorian"] | None = None
    channels: list[Literal["sms", "bale", "telegram", "email"]] = Field(
        default_factory=list, max_length=4
    )


class BookingIn(Strict):
    event_type_id: str = Field(max_length=40)
    start: datetime
    duration_min: int | None = Field(default=None, ge=5, le=480)
    slot_reservation_id: str | None = Field(default=None, max_length=40)
    guest: GuestIn
    answers: dict[str, Any] = Field(default_factory=dict)
    location_choice: str | None = Field(default=None, max_length=40)
    otp_token: str | None = Field(default=None, max_length=40)
    utm: dict[str, str] = Field(default_factory=dict)
    website: str | None = Field(default=None, max_length=200, description="honeypot, leave empty")
    embed: bool = False


class SelectIn(Strict):
    start: datetime
    guest: GuestIn
    answers: dict[str, Any] = Field(default_factory=dict)
    location_choice: str | None = Field(default=None, max_length=40)
    otp_token: str | None = Field(default=None, max_length=40)
    website: str | None = Field(default=None, max_length=200)


class RescheduleIn(Strict):
    time_zone: str | None = Field(default=None, min_length=1, max_length=64)
    calendar: Literal["jalali", "gregorian"] | None = None
    locale: Literal["fa", "en"] | None = None
    start: datetime
    reason: str | None = Field(default=None, max_length=300)


class CancelIn(Strict):
    reason_code: Literal["conflict", "no_longer_needed", "illness", "other"] = "other"
    message: str | None = Field(default=None, max_length=300)


class ReservationIn(Strict):
    event_type_id: str = Field(max_length=40)
    start: datetime
    duration_min: int | None = Field(default=None, ge=5, le=480)
    link_token: str | None = Field(default=None, max_length=64)


class OtpIn(Strict):
    event_type_id: str = Field(max_length=40)
    phone: str = Field(max_length=32)
    email: str | None = Field(default=None, max_length=200)


class OtpVerifyIn(Strict):
    otp_id: str = Field(max_length=40)
    code: str = Field(min_length=4, max_length=8)


class WindowIn(Strict):
    start: datetime
    end: datetime


class PreferencesIn(Strict):
    windows: list[WindowIn] = Field(min_length=1, max_length=3)
    note: str | None = Field(default=None, max_length=300)


class AbuseIn(Strict):
    target_kind: Literal["page", "event_type"]
    target: str = Field(max_length=60)
    reason: str = Field(min_length=3, max_length=300)
