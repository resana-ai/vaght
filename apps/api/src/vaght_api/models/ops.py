"""Public reference data (holidays, sudden closures), company closures, embeds, operations."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vaght_api.db import Base, TenantMixin, TimestampMixin


class HolidaySet(Base, TimestampMixin):
    """Official holidays of a region and Jalali year; a new version never edits an old one.
    Public data, so no tenant and no row-level security."""

    __tablename__ = "holiday_sets"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # hol_…
    region: Mapped[str] = mapped_column(String(20))
    year: Mapped[int] = mapped_column(Integer)  # Jalali
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft|published|superseded
    days: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(String(300), default="")
    entered_by: Mapped[str] = mapped_column(String(60))
    published_by: Mapped[str | None] = mapped_column(String(60), default=None)
    published_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (
        Index("uq_holiday_sets_version", "region", "year", "version", unique=True),
        Index(
            "uq_holiday_sets_published",
            "region",
            "year",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
    )


class SuddenClosure(Base, TimestampMixin):
    __tablename__ = "sudden_closures"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # cls_…
    regions: Mapped[list[str]] = mapped_column(ARRAY(String(20)))
    dates: Mapped[list[date]] = mapped_column(ARRAY(Date))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(16)), default=lambda: ["all"])
    cause: Mapped[str] = mapped_column(String(16), default="other")
    source_url: Mapped[str] = mapped_column(String(500))
    announced_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft|published|retracted
    entered_by: Mapped[str] = mapped_column(String(60))
    published_by: Mapped[str | None] = mapped_column(String(60), default=None)
    published_at: Mapped[datetime | None] = mapped_column(default=None)
    retracted_at: Mapped[datetime | None] = mapped_column(default=None)
    title_fa: Mapped[str | None] = mapped_column(String(200), default=None)


class ClosureProposal(Base, TenantMixin):
    """What a host did about one booking of a sudden closure (a proposal sent, or kept)."""

    __tablename__ = "closure_proposals"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    closure_id: Mapped[str] = mapped_column(String(40), index=True)
    booking_id: Mapped[str] = mapped_column(String(40), index=True)
    host_id: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default="proposed")  # proposed|accepted|kept
    alternatives: Mapped[list[str]] = mapped_column(ARRAY(String(30)), default=list)
    created_at: Mapped[datetime]


class OrgClosure(Base, TenantMixin, TimestampMixin):
    __tablename__ = "org_closures"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    dates: Mapped[list[date]] = mapped_column(ARRAY(Date))
    title: Mapped[str] = mapped_column(String(120))
    applies_to: Mapped[str] = mapped_column(String(20), default="team_event_types")


class EmbedConfig(Base, TenantMixin, TimestampMixin):
    __tablename__ = "embed_configs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # emb_…
    owner_kind: Mapped[str] = mapped_column(String(8))
    host_id: Mapped[str | None] = mapped_column(String(40), index=True)
    target_kind: Mapped[str] = mapped_column(String(12), default="page")  # page | event_type
    event_type_id: Mapped[str | None] = mapped_column(String(40), default=None)
    theme: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    allowed_origins: Mapped[list[str]] = mapped_column(ARRAY(String(200)), default=list)
    hide_header: Mapped[bool] = mapped_column(default=False)


class Operation(Base, TenantMixin, TimestampMixin):
    """An asynchronous job: an export, a bulk link run."""

    __tablename__ = "operations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # op_…
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(10), default="queued")
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    result_file_id: Mapped[str | None] = mapped_column(String(60), default=None)
    error: Mapped[str | None] = mapped_column(String(300), default=None)
    created_by: Mapped[str] = mapped_column(String(60))
    expires_at: Mapped[datetime]


class AbuseReport(Base):
    __tablename__ = "abuse_reports"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    target_kind: Mapped[str] = mapped_column(String(12))
    target_id: Mapped[str] = mapped_column(String(40), index=True)
    reason: Mapped[str] = mapped_column(String(300))
    reporter_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    status: Mapped[str] = mapped_column(String(10), default="open")
    decided_by: Mapped[str | None] = mapped_column(String(60), default=None)
    decision: Mapped[str | None] = mapped_column(String(20), default=None)
    created_at: Mapped[datetime]


class OpsRelease(Base):
    """A username ops handed out although it looks like a brand (spec §3 "آدرس شخصی")."""

    __tablename__ = "username_releases"

    username: Mapped[str] = mapped_column(String(30), primary_key=True)
    released_by: Mapped[str] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime]
