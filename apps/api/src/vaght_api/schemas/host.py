"""Request shapes of the host/team API."""

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")
SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,58}[a-z0-9])?$")
LocationKind = Literal[
    "in_person", "phone", "meet", "teams", "custom", "sohbat", "jitsi", "zoom", "zoom_managed"
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HostCreate(Strict):
    username: str = Field(min_length=3, max_length=30)
    display_name: str = Field(min_length=2, max_length=120)
    headline: str | None = Field(default=None, max_length=200)
    time_zone: str = Field(default="Asia/Tehran", max_length=64)
    locale: Literal["fa", "en"] = "fa"
    calendar_system: Literal["jalali", "gregorian"] | None = None
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    region: str | None = Field(default="IR-THR", max_length=20)


class HostPatch(Strict):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    headline: str | None = Field(default=None, max_length=200)
    time_zone: str | None = Field(default=None, max_length=64)
    locale: Literal["fa", "en"] | None = None
    calendar_system: Literal["jalali", "gregorian"] | None = None
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    status: Literal["active", "hidden"] | None = None


class UsernameIn(Strict):
    username: str = Field(min_length=3, max_length=30)


class SettingsPatch(Strict):
    notify_channels: list[Literal["in_app", "bale", "telegram", "email", "sms"]] | None = Field(
        default=None, max_length=5
    )
    daily_digest_at: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    guest_as_attendee: bool | None = None
    stale_calendar_policy: Literal["accept", "block"] | None = None
    max_open_bookings_per_phone: int | None = Field(default=None, ge=1, le=10)
    reminder_offsets: list[int] | None = Field(default=None, max_length=3)
    guest_retention_months: int | None = Field(default=None, ge=3, le=24)
    max_per_day: int | None = Field(default=None, ge=1, le=50)

    @field_validator("reminder_offsets")
    @classmethod
    def _offsets(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and any(not 10 <= v <= 7 * 24 * 60 for v in value):
            raise ValueError("each reminder is between 10 minutes and 7 days before")
        return value


class QuestionIn(Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")
    label_fa: str = Field(max_length=200)
    label_en: str | None = Field(default=None, max_length=200)
    type: Literal["text", "long_text", "choice", "multi_choice", "phone", "link"] = "text"
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _choices(self) -> QuestionIn:
        if self.type in {"choice", "multi_choice"}:
            if len(self.options) < 2 or len(set(self.options)) != len(self.options):
                raise ValueError("a choice question needs at least two different options")
        elif self.options:
            raise ValueError("only choice questions have options")
        return self


class LocationIn(Strict):
    """Use jitsi for a fresh private room per booking on the configured server, or meet for Google Calendar. Use zoom_managed for a Core-provisioned personal meeting. For zoom and teams supply a provider HTTPS meeting URL. Guests choose one location."""

    kind: LocationKind
    label: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, max_length=300)
    map_url: str | None = Field(default=None, max_length=300)
    url: str | None = Field(default=None, max_length=500)
    phone_by: Literal["host", "guest"] | None = None


class EventTypeIn(Strict):
    owner: Literal["host", "team"] = "host"
    slug: str = Field(max_length=60)
    title: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    kind: Literal["one_on_one", "round_robin", "collective", "group"] = "one_on_one"
    status: Literal["active", "hidden", "archived"] = "active"
    durations: list[int] = Field(default_factory=lambda: [30], min_length=1, max_length=4)
    slot_step_min: int = Field(default=15, ge=5, le=60)
    locations: list[LocationIn] = Field(default_factory=list, max_length=3)
    buffer_before: int = Field(default=0, ge=0, le=120)
    buffer_after: int = Field(default=0, ge=0, le=120)
    min_notice_min: int = Field(default=240, ge=0, le=30 * 24 * 60)
    window_days: int = Field(default=60, ge=1, le=180)
    daily_cap: int | None = Field(default=None, ge=1, le=100)
    weekly_cap: int | None = Field(default=None, ge=1, le=500)
    questions: list[QuestionIn] = Field(default_factory=list, max_length=10)
    require_phone_otp: bool = False
    schedule_id: str | None = None
    self_service_cutoff_min: int = Field(default=120, ge=0, le=72 * 60)
    allow_agent_bookings: bool = True
    requires_approval: bool = Field(
        default=False, description="A booking waits for the host's yes before it is confirmed"
    )
    stale_calendar_policy: Literal["accept", "block"] | None = None
    host_note: str | None = Field(default=None, max_length=500)
    privacy_note: str | None = Field(default=None, max_length=300)
    contact_required: Literal["any", "phone", "email"] = "any"
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    pool_id: str | None = None
    required_host_ids: list[str] = Field(default_factory=list, max_length=8)
    pool_any_of: list[dict[str, Any]] = Field(default_factory=list, max_length=3)
    coordinator_ids: list[str] = Field(default_factory=list, max_length=20)
    time_zone: str | None = Field(default=None, max_length=64)

    @field_validator("slug")
    @classmethod
    def _slug(cls, value: str) -> str:
        value = value.strip().lower()
        if not SLUG.match(value):
            raise ValueError("a–z, 0–9 and hyphens")
        return value

    @field_validator("durations")
    @classmethod
    def _durations(cls, value: list[int]) -> list[int]:
        if any(not 5 <= d <= 480 for d in value) or len(set(value)) != len(value):
            raise ValueError("durations are distinct, 5–480 minutes")
        return value

    @model_validator(mode="after")
    def _kinds(self) -> EventTypeIn:
        if self.owner == "team" and self.kind == "one_on_one":
            raise ValueError("a team event type is round_robin or collective")
        if self.owner == "host" and self.kind in {"round_robin", "collective"}:
            raise ValueError("round_robin and collective belong to a team")
        return self


EVENT_TYPE_CLEARABLE = frozenset(
    {
        "description",
        "daily_cap",
        "weekly_cap",
        "schedule_id",
        "stale_calendar_policy",
        "host_note",
        "privacy_note",
        "accent",
        "pool_id",
        "time_zone",
    }
)


class EventTypePatch(Strict):
    slug: str | None = Field(default=None, max_length=60)
    title: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["active", "hidden", "archived"] | None = None
    durations: list[int] | None = Field(default=None, min_length=1, max_length=4)
    slot_step_min: int | None = Field(default=None, ge=5, le=60)
    locations: list[LocationIn] | None = Field(default=None, max_length=3)
    buffer_before: int | None = Field(default=None, ge=0, le=120)
    buffer_after: int | None = Field(default=None, ge=0, le=120)
    min_notice_min: int | None = Field(default=None, ge=0, le=30 * 24 * 60)
    window_days: int | None = Field(default=None, ge=1, le=180)
    daily_cap: int | None = Field(default=None, ge=1, le=100)
    weekly_cap: int | None = Field(default=None, ge=1, le=500)
    questions: list[QuestionIn] | None = Field(default=None, max_length=10)
    require_phone_otp: bool | None = None
    schedule_id: str | None = None
    self_service_cutoff_min: int | None = Field(default=None, ge=0, le=72 * 60)
    allow_agent_bookings: bool | None = None
    requires_approval: bool | None = None
    stale_calendar_policy: Literal["accept", "block"] | None = None
    host_note: str | None = Field(default=None, max_length=500)
    privacy_note: str | None = Field(default=None, max_length=300)
    contact_required: Literal["any", "phone", "email"] | None = None
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    pool_id: str | None = None
    required_host_ids: list[str] | None = Field(default=None, max_length=8)
    pool_any_of: list[dict[str, Any]] | None = Field(default=None, max_length=3)
    coordinator_ids: list[str] | None = Field(default=None, max_length=20)
    time_zone: str | None = Field(default=None, max_length=64)


class RuleIn(Strict):
    weekday: int = Field(ge=0, le=6, description="0 = Saturday … 6 = Friday")
    start: str = Field(pattern=HHMM.pattern)
    end: str = Field(pattern=HHMM.pattern)

    @model_validator(mode="after")
    def _order(self) -> RuleIn:
        if (self.end != "24:00" and self.end <= self.start) or self.start == "24:00":
            raise ValueError("end must be after start")
        return self


class ScheduleIn(Strict):
    name: str = Field(min_length=1, max_length=80)
    time_zone: str = Field(default="Asia/Tehran", max_length=64)
    rules: list[RuleIn] = Field(default_factory=list, max_length=60)
    is_default: bool = False
    active_from: date | None = None
    active_to: date | None = None
    region: str | None = Field(default="IR-THR", max_length=20)
    respect_holidays: bool = True
    respect_sudden_closures: bool = True
    closure_scopes: list[Literal["all", "government", "education", "banks"]] = Field(
        default=["all"], max_length=4
    )

    @model_validator(mode="after")
    def _range(self) -> ScheduleIn:
        if (self.active_from is None) != (self.active_to is None):
            raise ValueError("a dated plan needs both active_from and active_to")
        if self.active_from and self.active_to and self.active_to < self.active_from:
            raise ValueError("active_to is before active_from")
        return self


class SchedulePatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    time_zone: str | None = Field(default=None, max_length=64)
    rules: list[RuleIn] | None = Field(default=None, max_length=60)
    active_from: date | None = None
    active_to: date | None = None
    region: str | None = Field(default=None, max_length=20)
    respect_holidays: bool | None = None
    respect_sudden_closures: bool | None = None
    closure_scopes: list[Literal["all", "government", "education", "banks"]] | None = Field(
        default=None, max_length=4
    )


class OverrideIn(Strict):
    kind: Literal["closed", "add", "replace"]
    intervals: list[dict[str, str]] = Field(default_factory=list, max_length=12)
    note: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _intervals(self) -> OverrideIn:
        for i in self.intervals:
            if not (HHMM.match(i.get("start", "")) and HHMM.match(i.get("end", ""))) or (
                i["end"] != "24:00" and i["end"] <= i["start"]
            ):
                raise ValueError("intervals are {start, end} as HH:MM")
        if self.kind in {"add", "replace"} and not self.intervals:
            raise ValueError("add and replace need intervals")
        return self


class ExplainQuery(Strict):
    event_type_id: str
    start: datetime
    host_id: str | None = None


class AvailabilityQueryIn(Strict):
    event_type_id: str | None = None
    required_hosts: list[str] = Field(default_factory=list, max_length=8)
    pools: list[dict[str, Any]] = Field(default_factory=list, max_length=3)
    duration_min: int = Field(ge=5, le=480)
    from_: datetime = Field(alias="from")
    to: datetime
    tz: str = "Asia/Tehran"


class CalendarConnectIn(Strict):
    provider: Literal["resana", "google", "microsoft", "caldav", "fake", "internal"]
    scope_level: Literal["freebusy", "events"] = "freebusy"
    return_to: str | None = Field(default=None, max_length=500)
    connection_id: str | None = Field(default=None, max_length=60)
    label: str | None = Field(default=None, max_length=120)
    calendar_ref: str = Field(default="primary", max_length=200)
    write_target: bool = False


class CalendarPatch(Strict):
    check_conflicts: bool | None = None
    write_target: bool | None = None
    scope_level: Literal["freebusy", "events"] | None = None
    label: str | None = Field(default=None, max_length=120)


class ManualBookingIn(Strict):
    event_type_id: str
    start: datetime
    guest_name: str = Field(min_length=2, max_length=120)
    guest_phone: str | None = Field(default=None, max_length=32)
    guest_email: str | None = Field(default=None, max_length=200)
    guest_time_zone: str = "Asia/Tehran"
    duration_min: int | None = Field(default=None, ge=5, le=480)
    location_choice: str | None = None
    note: str | None = Field(default=None, max_length=300)


class HostRescheduleIn(Strict):
    start: datetime
    reason: str | None = Field(default=None, max_length=300)


class HostCancelIn(Strict):
    reason_code: Literal["conflict", "no_longer_needed", "illness", "other"] = "other"
    message: str | None = Field(default=None, max_length=300)


class NoShowIn(Strict):
    party: Literal["guest", "host"] = "guest"


class ReassignIn(Strict):
    from_host_id: str
    coverage_pool_id: str | None = None
    expected_version: int | None = Field(default=None, ge=1)
    to_host_id: str | None = None


class RequestRescheduleIn(Strict):
    reason: str | None = Field(default=None, max_length=300)


class HoldsIn(Strict):
    count: int = Field(default=0, ge=0, le=3)
    ttl_hours: int = Field(default=24, ge=1, le=72)
    from_: datetime | None = Field(default=None, alias="from")
    to: datetime | None = None


class LinkIn(Strict):
    event_type_id: str
    required_hosts: list[str] = Field(default_factory=list, max_length=8)
    pool_any_of: list[dict[str, Any]] = Field(default_factory=list, max_length=3)
    holds: HoldsIn = Field(default_factory=HoldsIn)
    prefill: dict[str, str] = Field(default_factory=dict)
    max_uses: int = Field(default=1, ge=1, le=5)
    expires_in_days: int = Field(default=7, ge=1, le=30)
    external_ref: str | None = Field(default=None, max_length=120)


class SendLinkIn(Strict):
    channel: Literal["sms", "email"] | None = None
    to: str | None = Field(default=None, max_length=200)
    locale: Literal["fa", "en"] = "fa"


class HoldIn(Strict):
    event_type_id: str
    start: datetime
    hosts: list[str] = Field(default_factory=list, max_length=8)
    ttl_hours: int = Field(default=24, ge=1, le=72)


class HoldPatch(Strict):
    extend_hours: int = Field(ge=1, le=72)


class PoolIn(Strict):
    name: str = Field(min_length=2, max_length=120)
    strategy: Literal["balanced", "max_availability", "priority"] = "balanced"
    coordinator_ids: list[str] = Field(default_factory=list, max_length=20)


class PoolPatch(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    strategy: Literal["balanced", "max_availability", "priority"] | None = None
    coordinator_ids: list[str] | None = Field(default=None, max_length=20)


class MemberIn(Strict):
    host_id: str
    weight: int = Field(default=1, ge=1, le=10)
    priority: int = Field(default=3, ge=1, le=5)
    daily_cap: int | None = Field(default=None, ge=1, le=50)
    weekly_cap: int | None = Field(default=None, ge=1, le=250)
    approve_no_busy: bool = False


class MemberPatch(Strict):
    weight: int | None = Field(default=None, ge=1, le=10)
    priority: int | None = Field(default=None, ge=1, le=5)
    daily_cap: int | None = Field(default=None, ge=1, le=50)
    weekly_cap: int | None = Field(default=None, ge=1, le=250)
    paused_until: datetime | None = None
    approve_no_busy: bool | None = None


class OrgSettingsPatch(Strict):
    slug: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
    display_name: str | None = Field(default=None, max_length=120)
    show_members: bool | None = None
    weekend_days: list[int] | None = Field(default=None, max_length=7)
    reminder_defaults: list[int] | None = Field(default=None, max_length=3)
    allowed_locations: list[LocationKind] | None = None
    sms_monthly_cap: int | None = Field(default=None, ge=0, le=100000)
    hold_defaults: dict[str, int] | None = None
    pool_strategy_default: Literal["balanced", "max_availability", "priority"] | None = None
    guest_retention_months: int | None = Field(default=None, ge=3, le=24)
    team_page_enabled: bool | None = None


class OrgClosureIn(Strict):
    dates: list[date] = Field(min_length=1, max_length=400)
    title: str = Field(min_length=2, max_length=120)
    applies_to: Literal["team_event_types", "all_members"] = "team_event_types"


class EmbedIn(Strict):
    target: Literal["page", "event_type"] = "page"
    event_type_id: str | None = None
    theme: dict[str, Any] = Field(default_factory=dict)
    allowed_origins: list[str] = Field(default_factory=list, max_length=10)
    hide_header: bool = False


class EmbedPatch(Strict):
    theme: dict[str, Any] | None = None
    allowed_origins: list[str] | None = Field(default=None, max_length=10)
    hide_header: bool | None = None


class ExportIn(Strict):
    group_by: Literal["day", "week", "month"] | None = Field(
        default=None,
        description="Export aggregate CSV counts by period. Requires from/to and omits guest data.",
    )
    cal: Literal["jalali", "gregorian"] = "jalali"
    format: Literal["csv", "json"] = "csv"
    status: list[str] | None = None
    from_: datetime | None = Field(default=None, alias="from")
    to: datetime | None = None
    include_contact: bool = False


class ProposeIn(Strict):
    booking_ids: list[str] = Field(default_factory=list, max_length=500)
    all: bool = False
