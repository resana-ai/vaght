"""Hosts and what defines their time: schedules, calendars, busy cache, settings (spec §5)."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSTZRANGE
from sqlalchemy.orm import Mapped, mapped_column

from vaght_api.db import Base, TenantMixin, TimestampMixin, VersionMixin
from vaght_api.domain.meetings import LOCATION_KINDS


class Host(Base, TenantMixin, TimestampMixin, VersionMixin):
    """A person who gives time, and their page ``/{username}``."""

    __tablename__ = "hosts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # hst_…
    user_id: Mapped[str] = mapped_column(String(40))  # Resana user
    username: Mapped[str] = mapped_column(String(30))
    display_name: Mapped[str] = mapped_column(String(120))
    headline: Mapped[str | None] = mapped_column(String(200), default=None)
    time_zone: Mapped[str] = mapped_column(String(64), default="Asia/Tehran")
    locale: Mapped[str] = mapped_column(String(2), default="fa")
    calendar_system: Mapped[str] = mapped_column(String(10), default="jalali")
    status: Mapped[str] = mapped_column(
        String(16), default="active"
    )  # active | hidden | suspended | uninstalled
    email: Mapped[str | None] = mapped_column(String(200), default=None)  # for the host's own mail
    phone: Mapped[str | None] = mapped_column(String(20), default=None)  # E.164, the host's own
    onboarded_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (
        Index("uq_hosts_username", text("lower(username)"), unique=True),
        Index("uq_hosts_user_tenant", "user_id", "tenant_id", unique=True),
    )


class UsernameHistory(Base, TenantMixin):
    """Former addresses: 301 for 90 days, locked for 180 days against look-alike phishing."""

    __tablename__ = "username_history"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    old_username: Mapped[str] = mapped_column(String(30))
    host_id: Mapped[str | None] = mapped_column(ForeignKey("hosts.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime]
    redirect_until: Mapped[datetime]
    locked_until: Mapped[datetime]

    __table_args__ = (Index("ix_username_history_old", text("lower(old_username)")),)


class HostSettings(Base, TenantMixin, TimestampMixin, VersionMixin):
    __tablename__ = "host_settings"

    host_id: Mapped[str] = mapped_column(
        ForeignKey("hosts.id", ondelete="CASCADE"), primary_key=True
    )
    notify_channels: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)), default=lambda: ["in_app", "bale"]
    )
    daily_digest_at: Mapped[str | None] = mapped_column(String(5), default=None)  # "08:00"
    guest_as_attendee: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_calendar_policy: Mapped[str] = mapped_column(String(24), default="accept")
    max_open_bookings_per_phone: Mapped[int] = mapped_column(Integer, default=3)
    reminder_offsets: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [1440, 60])
    guest_retention_months: Mapped[int] = mapped_column(Integer, default=12)
    quiet_notifications: Mapped[bool] = mapped_column(Boolean, default=True)
    max_per_day: Mapped[int | None] = mapped_column(Integer, default=None)  # whole-host daily cap


class OrgSettings(Base, TenantMixin, TimestampMixin, VersionMixin):
    __tablename__ = "org_settings"

    tenant_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    slug: Mapped[str | None] = mapped_column(String(40), default=None)  # /t/{org-slug}
    display_name: Mapped[str | None] = mapped_column(String(120), default=None)
    show_members: Mapped[bool] = mapped_column(Boolean, default=False)
    weekend_days: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [6])
    reminder_defaults: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [1440, 60])
    allowed_locations: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)),
        default=lambda: list(LOCATION_KINDS),
    )
    sms_monthly_cap: Mapped[int | None] = mapped_column(Integer, default=None)
    hold_defaults: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=lambda: {"count": 3, "ttl_hours": 24, "expires_in_days": 7}
    )
    pool_strategy_default: Mapped[str] = mapped_column(String(20), default="balanced")
    guest_retention_months: Mapped[int] = mapped_column(Integer, default=12)
    team_page_enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    __table_args__ = (Index("uq_org_settings_slug", text("lower(slug)"), unique=True),)


class Schedule(Base, TenantMixin, TimestampMixin, VersionMixin):
    """A weekly working-hours plan; a dated plan (Ramadan, summer) wins inside its range."""

    __tablename__ = "schedules"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # sch_…
    host_id: Mapped[str] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    time_zone: Mapped[str] = mapped_column(String(64))
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # weekday,start,end
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    active_from: Mapped[date | None] = mapped_column(Date, default=None)
    active_to: Mapped[date | None] = mapped_column(Date, default=None)
    region: Mapped[str | None] = mapped_column(String(20), default=None)  # IR, IR-THR, … or none
    respect_holidays: Mapped[bool] = mapped_column(Boolean, default=True)
    respect_sudden_closures: Mapped[bool] = mapped_column(Boolean, default=True)
    closure_scopes: Mapped[list[str]] = mapped_column(ARRAY(String(16)), default=lambda: ["all"])

    __table_args__ = (
        Index(
            "uq_schedules_default",
            "host_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )


class DateOverride(Base, TenantMixin):
    __tablename__ = "date_overrides"

    schedule_id: Mapped[str] = mapped_column(
        ForeignKey("schedules.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # closed | add | replace
    intervals: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    note: Mapped[str | None] = mapped_column(String(120), default=None)


class CalendarLink(Base, TenantMixin, TimestampMixin):
    """A connected calendar: Core ``integrations`` holds the token, this row holds the roles."""

    __tablename__ = "calendar_links"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # cal_…
    host_id: Mapped[str] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str | None] = mapped_column(String(60), default=None)  # Core connection
    provider: Mapped[str] = mapped_column(
        String(16)
    )  # google | microsoft | caldav | internal | fake
    label: Mapped[str] = mapped_column(String(120), default="")  # shown to the host, no event data
    calendar_ref: Mapped[str] = mapped_column(String(200), default="primary")
    check_conflicts: Mapped[bool] = mapped_column(Boolean, default=True)
    write_target: Mapped[bool] = mapped_column(Boolean, default=False)
    # Consent is pending. Never displace the active calendar before Core confirms the grant.
    pending_write_target: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    scope_level: Mapped[str] = mapped_column(String(10), default="freebusy")  # freebusy | events
    status: Mapped[str] = mapped_column(
        String(16), default="active"
    )  # pending | active | error | revoked
    last_synced_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(String(300), default=None)
    error_since: Mapped[datetime | None] = mapped_column(default=None)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    next_poll_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (
        Index(
            "uq_calendar_links_write_target",
            "host_id",
            unique=True,
            postgresql_where=text("write_target AND status <> 'revoked'"),
        ),
        Index("ix_calendar_links_poll", "next_poll_at", postgresql_where=text("status = 'active'")),
    )


class BusyInterval(Base, TenantMixin):
    """Cached busy time of one calendar: start and end only. There is no title, attendee or
    description column and there never will be (spec §10.1; a schema test enforces it)."""

    __tablename__ = "busy_intervals"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    calendar_link_id: Mapped[str] = mapped_column(
        ForeignKey("calendar_links.id", ondelete="CASCADE")
    )
    during: Mapped[Any] = mapped_column(TSTZRANGE)
    fetched_at: Mapped[datetime]

    __table_args__ = (
        Index("ix_busy_during", "calendar_link_id", "during", postgresql_using="gist"),
    )


class CalendarFeed(Base, TenantMixin, TimestampMixin):
    """The private ``webcal://`` feed of a host's Vaght bookings (revocable)."""

    __tablename__ = "calendar_feeds"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    host_id: Mapped[str] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    last_read_at: Mapped[datetime | None] = mapped_column(default=None)


class Notice(Base, TenantMixin):
    """In-app alert for a host: conflicts, a calendar that stopped, a sudden closure."""

    __tablename__ = "notices"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    host_id: Mapped[str] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(
        String(32)
    )  # conflict | calendar_down | closure | write_failed…
    severity: Mapped[str] = mapped_column(String(10), default="warning")
    subject_id: Mapped[str | None] = mapped_column(String(40), default=None)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # ids and enums only
    created_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (
        Index(
            "uq_notices_open",
            "host_id",
            "kind",
            "subject_id",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )


_ = Text  # re-exported for the booking module's long text columns


class CalendarWrite(Base, TenantMixin, TimestampMixin):
    """A pending change to a host's external calendar: create, update or delete the event of a
    booking. Retried with exponential backoff for 24 hours; a booking is never cancelled because a
    write failed (spec §3 "قطعی Provider")."""

    __tablename__ = "calendar_writes"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # cwr_…
    booking_id: Mapped[str] = mapped_column(String(40), index=True)
    host_id: Mapped[str] = mapped_column(String(40))
    calendar_link_id: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(8))  # create | copy | delete
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime]
    give_up_at: Mapped[datetime]
    external_event_id: Mapped[str | None] = mapped_column(String(200), default=None)
    last_error: Mapped[str | None] = mapped_column(String(300), default=None)

    __table_args__ = (
        Index(
            "ix_calendar_writes_due", "next_attempt_at", postgresql_where=text("status = 'pending'")
        ),
    )


class TestCalendarEvent(Base, TenantMixin):
    """The "test calendar" provider: a local stand-in for a CalDAV server so calendar sync can be
    run and tested with no account. It holds events with titles like a real calendar, and Vaght
    still reads nothing but their start and end."""

    __tablename__ = "test_calendar_events"
    __test__ = False  # not a pytest class

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    calendar_link_id: Mapped[str] = mapped_column(String(40), index=True)
    during: Mapped[Any] = mapped_column(TSTZRANGE)
    summary: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(10), default="external")  # external | vaght
