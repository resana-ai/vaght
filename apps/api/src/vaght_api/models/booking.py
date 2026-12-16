"""Event types, pools, bookings, holds and links (spec §5)."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSTZRANGE, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from vaght_api.db import Base, TenantMixin, TimestampMixin, VersionMixin


class EventType(Base, TenantMixin, TimestampMixin, VersionMixin):
    """A kind of meeting a host or a team offers."""

    __tablename__ = "event_types"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # evt_…
    owner_kind: Mapped[str] = mapped_column(String(8))  # host | team
    host_id: Mapped[str | None] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"))
    slug: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    kind: Mapped[str] = mapped_column(String(16), default="one_on_one")
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|hidden|archived
    durations: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [30])
    slot_step_min: Mapped[int] = mapped_column(Integer, default=15)
    locations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    buffer_before: Mapped[int] = mapped_column(Integer, default=0)
    buffer_after: Mapped[int] = mapped_column(Integer, default=0)
    min_notice_min: Mapped[int] = mapped_column(Integer, default=240)
    window_days: Mapped[int] = mapped_column(Integer, default=60)
    daily_cap: Mapped[int | None] = mapped_column(Integer, default=None)
    weekly_cap: Mapped[int | None] = mapped_column(Integer, default=None)
    questions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    require_phone_otp: Mapped[bool] = mapped_column(Boolean, default=False)
    schedule_id: Mapped[str | None] = mapped_column(
        ForeignKey("schedules.id", ondelete="SET NULL"), default=None
    )
    self_service_cutoff_min: Mapped[int] = mapped_column(Integer, default=120)
    allow_agent_bookings: Mapped[bool] = mapped_column(Boolean, default=True)
    stale_calendar_policy: Mapped[str | None] = mapped_column(String(24), default=None)
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    price: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    host_note: Mapped[str | None] = mapped_column(String(500), default=None)
    privacy_note: Mapped[str | None] = mapped_column(String(300), default=None)
    contact_required: Mapped[str] = mapped_column(String(8), default="any")  # any|phone|email
    accent: Mapped[str | None] = mapped_column(String(9), default=None)
    # teams
    pool_id: Mapped[str | None] = mapped_column(
        ForeignKey("pools.id", ondelete="SET NULL"), default=None
    )
    required_host_ids: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    pool_any_of: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    coordinator_ids: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)  # user ids
    time_zone: Mapped[str | None] = mapped_column(String(64), default=None)  # team display zone

    __table_args__ = (
        Index(
            "uq_event_types_host_slug",
            "host_id",
            text("lower(slug)"),
            unique=True,
            postgresql_where=text("owner_kind = 'host'"),
        ),
        Index(
            "uq_event_types_team_slug",
            "tenant_id",
            text("lower(slug)"),
            unique=True,
            postgresql_where=text("owner_kind = 'team'"),
        ),
    )


class Pool(Base, TenantMixin, TimestampMixin, VersionMixin):
    """Interviewers (or any hosts) a team event type draws from."""

    __tablename__ = "pools"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # pool_…
    name: Mapped[str] = mapped_column(String(120))
    strategy: Mapped[str] = mapped_column(String(20), default="balanced")
    coordinator_ids: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | readonly


class PoolMember(Base, TenantMixin, TimestampMixin):
    __tablename__ = "pool_members"

    pool_id: Mapped[str] = mapped_column(
        ForeignKey("pools.id", ondelete="CASCADE"), primary_key=True
    )
    host_id: Mapped[str] = mapped_column(
        ForeignKey("hosts.id", ondelete="CASCADE"), primary_key=True
    )
    weight: Mapped[int] = mapped_column(Integer, default=1)
    priority: Mapped[int] = mapped_column(Integer, default=3)
    daily_cap: Mapped[int | None] = mapped_column(Integer, default=None)
    weekly_cap: Mapped[int | None] = mapped_column(Integer, default=None)
    paused_until: Mapped[datetime | None] = mapped_column(default=None)
    no_busy_approved: Mapped[bool] = mapped_column(Boolean, default=False)


class RoundRobinState(Base, TenantMixin):
    """Fairness memory: bookings of the member in the window, and when they were last chosen."""

    __tablename__ = "round_robin_state"

    pool_id: Mapped[str] = mapped_column(
        ForeignKey("pools.id", ondelete="CASCADE"), primary_key=True
    )
    host_id: Mapped[str] = mapped_column(
        ForeignKey("hosts.id", ondelete="CASCADE"), primary_key=True
    )
    bookings_in_window: Mapped[int] = mapped_column(Integer, default=0)
    last_assigned_at: Mapped[datetime | None] = mapped_column(default=None)
    window_days: Mapped[int] = mapped_column(Integer, default=30)
    recomputed_at: Mapped[datetime | None] = mapped_column(default=None)


class SchedulingLink(Base, TenantMixin, TimestampMixin):
    """A one-time (or few-times) link for a candidate, optionally with holds."""

    __tablename__ = "scheduling_links"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # lnk_…
    event_type_id: Mapped[str] = mapped_column(ForeignKey("event_types.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_enc: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)  # to send it again
    created_by: Mapped[str] = mapped_column(String(60))  # user id (or "agent:<id>")
    prefill_enc: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)  # encrypted JSON
    required_host_ids: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    pool_any_of: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    max_uses: Mapped[int] = mapped_column(Integer, default=1)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|used|expired|revoked
    expires_at: Mapped[datetime]
    external_ref: Mapped[str | None] = mapped_column(String(120), default=None)
    hold_ttl_hours: Mapped[int] = mapped_column(Integer, default=24)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    last_sent_at: Mapped[datetime | None] = mapped_column(default=None)
    source: Mapped[str] = mapped_column(String(8), default="api")  # api | mcp
    agent_run_id: Mapped[str | None] = mapped_column(String(60), default=None)
    closed_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (
        Index("ix_links_expiry", "expires_at", postgresql_where=text("status = 'active'")),
        Index("ix_links_external_ref", "tenant_id", "external_ref"),
    )


class Hold(Base, TenantMixin, TimestampMixin):
    __tablename__ = "holds"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # hld_…
    scheduling_link_id: Mapped[str | None] = mapped_column(
        ForeignKey("scheduling_links.id", ondelete="CASCADE"), index=True
    )
    event_type_id: Mapped[str] = mapped_column(ForeignKey("event_types.id", ondelete="CASCADE"))
    host_ids: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    start_at: Mapped[datetime]
    end_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    max_expires_at: Mapped[datetime]  # created + 72 h: extensions stop here
    status: Mapped[str] = mapped_column(String(10), default="active")
    created_by: Mapped[str] = mapped_column(String(60))
    notified_expiring: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index("ix_holds_active", "expires_at", postgresql_where=text("status = 'active'")),
    )


class LinkPreference(Base, TenantMixin):
    """ "None of these fits": up to three windows the candidate prefers."""

    __tablename__ = "link_preferences"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    scheduling_link_id: Mapped[str] = mapped_column(
        ForeignKey("scheduling_links.id", ondelete="CASCADE"), index=True
    )
    windows: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    submitted_at: Mapped[datetime]


class Booking(Base, TenantMixin, TimestampMixin):
    __tablename__ = "bookings"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # bkg_…
    event_type_id: Mapped[str] = mapped_column(ForeignKey("event_types.id", ondelete="RESTRICT"))
    host_ids: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    start_at: Mapped[datetime]
    end_at: Mapped[datetime]
    duration_min: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="confirmed")
    guest_time_zone: Mapped[str] = mapped_column(String(64), default="Asia/Tehran")
    guest_calendar: Mapped[str] = mapped_column(String(10), default="jalali")
    location_kind: Mapped[str] = mapped_column(String(16), default="custom")
    location_detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    external_event_ids: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    calendar_write: Mapped[str] = mapped_column(
        String(10), default="none"
    )  # none|pending|ok|failed
    source: Mapped[str] = mapped_column(String(8), default="page")
    external_ref: Mapped[str | None] = mapped_column(String(120), default=None)
    previous_booking_id: Mapped[str | None] = mapped_column(String(40), default=None)
    chain_id: Mapped[str | None] = mapped_column(String(40), default=None)
    reschedule_count: Mapped[int] = mapped_column(Integer, default=0)
    attendance_confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    no_show_party: Mapped[str | None] = mapped_column(String(8), default=None)
    no_show_at: Mapped[datetime | None] = mapped_column(default=None)
    ask_attendance_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)
    cancelled_by: Mapped[str | None] = mapped_column(String(8), default=None)
    cancel_reason_code: Mapped[str | None] = mapped_column(String(24), default=None)
    late_cancel: Mapped[bool] = mapped_column(Boolean, default=False)
    utm: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    agent_run_id: Mapped[str | None] = mapped_column(String(60), default=None)
    approval_id: Mapped[str | None] = mapped_column(String(60), default=None)
    series_id: Mapped[str | None] = mapped_column(String(40), default=None)
    loop_id: Mapped[str | None] = mapped_column(String(40), default=None)
    scheduling_link_id: Mapped[str | None] = mapped_column(
        ForeignKey("scheduling_links.id", ondelete="SET NULL"), default=None
    )
    policy_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    conflict_noticed: Mapped[bool] = mapped_column(Boolean, default=False)
    sohbat_session_id: Mapped[str | None] = mapped_column(String(60), default=None)
    version: Mapped[int] = mapped_column(Integer, default=1)

    __table_args__ = (
        Index("ix_bookings_type_time", "event_type_id", "start_at"),
        Index("ix_bookings_tenant_status_start", "tenant_id", "status", "start_at"),
        Index("ix_bookings_hosts", "host_ids", postgresql_using="gin"),
        Index("ix_bookings_external_ref", "tenant_id", "external_ref"),
        Index("ix_bookings_chain", "chain_id"),
        Index(
            "ix_bookings_ask",
            "end_at",
            postgresql_where=text("status = 'confirmed' AND completed_at IS NULL"),
        ),
    )


class Guest(Base, TenantMixin, TimestampMixin):
    """The person who booked. Name and one contact are enough; everything else is optional."""

    __tablename__ = "guests"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # gst_…
    booking_id: Mapped[str] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str | None] = mapped_column(String(120))
    phone_enc: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    phone_key: Mapped[str | None] = mapped_column(String(64), index=True)  # HMAC for limits
    phone_is_iranian: Mapped[bool] = mapped_column(Boolean, default=False)
    email_enc: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    resana_user_id: Mapped[str | None] = mapped_column(String(40), index=True, default=None)
    answers_enc: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    channels: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list)
    locale: Mapped[str] = mapped_column(String(2), default="fa")
    manage_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    manage_token_enc: Mapped[bytes | None] = mapped_column(
        LargeBinary, default=None
    )  # for messages
    anonymised_at: Mapped[datetime | None] = mapped_column(default=None)
    quiet_override: Mapped[bool] = mapped_column(Boolean, default=False)


class HostBlock(Base, TenantMixin):
    """The time an active booking or hold takes from one host, buffers included.

    ``EXCLUDE USING gist (host_id WITH =, blocked WITH &&) WHERE (active)`` makes a double booking
    impossible whatever the application does (spec §5): two transactions that pick the same host
    and overlapping time cannot both commit.
    """

    __tablename__ = "host_blocks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    host_id: Mapped[str] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"))
    blocked: Mapped[Any] = mapped_column(TSTZRANGE)
    source: Mapped[str] = mapped_column(String(8))  # booking | hold
    source_id: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(default=None)  # holds only

    __table_args__ = (
        ExcludeConstraint(
            ("host_id", "="),
            ("blocked", "&&"),
            using="gist",
            where=text("active"),
            name="ex_host_blocks_no_overlap",
        ),
        Index("ix_host_blocks_source", "source", "source_id"),
    )


class Reminder(Base, TenantMixin):
    __tablename__ = "reminders"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # rem_…
    booking_id: Mapped[str] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32), default="reminder")  # reminder | confirmation | …
    audience: Mapped[str] = mapped_column(String(8), default="guest")  # guest | host
    channel: Mapped[str] = mapped_column(String(10))  # sms | bale | telegram | email
    offset_min: Mapped[int] = mapped_column(Integer, default=0)
    send_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(12), default="scheduled")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    comms_notification_id: Mapped[str | None] = mapped_column(String(60), default=None)
    sent_at: Mapped[datetime | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime]

    __table_args__ = (
        Index("ix_reminders_due", "send_at", postgresql_where=text("status = 'scheduled'")),
    )


class BookingEvent(Base, TenantMixin):
    """History of one booking: who did what, never what was said."""

    __tablename__ = "booking_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    booking_id: Mapped[str] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(8))  # host|guest|agent|system|ops
    actor_id: Mapped[str | None] = mapped_column(String(60), default=None)
    agent_run_id: Mapped[str | None] = mapped_column(String(60), default=None)
    approval_id: Mapped[str | None] = mapped_column(String(60), default=None)
    at: Mapped[datetime]
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class OtpChallenge(Base, TenantMixin):
    """A guest's phone confirmation; the code is sent through Core and checked there."""

    __tablename__ = "otp_challenges"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    host_id: Mapped[str] = mapped_column(String(40), index=True)
    phone_key: Mapped[str] = mapped_column(String(64), index=True)
    core_otp_id: Mapped[str | None] = mapped_column(String(60), default=None)
    channel: Mapped[str] = mapped_column(String(8), default="sms")
    destination_masked: Mapped[str] = mapped_column(String(40), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime]
    verified_at: Mapped[datetime | None] = mapped_column(default=None)
    used_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime]


_ = date, Date, ForeignKey
