"""Outreach state: sequences of messages with send windows and caps, and suppressions."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, Timestamps, jsonb_dict, jsonb_list


class Sequence(Timestamps, Base):
    __tablename__ = "sequences"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    product: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="active")
    sender: Mapped[dict[str, Any]] = jsonb_dict()
    steps: Mapped[list[dict[str, Any]]] = jsonb_list()
    send_window: Mapped[dict[str, Any]] = jsonb_dict()
    stop_on_reply: Mapped[bool] = mapped_column(Boolean, default=True)


class Enrollment(Timestamps, Base):
    __tablename__ = "enrollments"
    __table_args__ = (Index("ix_enrollments_status_due_at", "status", "due_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    sequence_id: Mapped[str] = mapped_column(
        ForeignKey("sequences.id", ondelete="CASCADE"), index=True
    )
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    ref: Mapped[str] = mapped_column(String(120), index=True)
    recipient_sealed: Mapped[str] = mapped_column(Text)
    contact_hashes: Mapped[dict[str, str]] = jsonb_dict()
    variables_sealed: Mapped[str | None] = mapped_column(Text)
    channels: Mapped[list[str] | None] = mapped_column(ARRAY(String(20)))
    next_step: Mapped[int] = mapped_column(Integer, default=1)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="active")
    stopped_reason: Mapped[str | None] = mapped_column(String(80))


class Suppression(Base):
    __tablename__ = "suppressions"

    org_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    channel: Mapped[str] = mapped_column(String(20), primary_key=True)
    contact_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    reason: Mapped[str] = mapped_column(String(80))
    product: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LaborLawPack(Base):
    """Iranian labour-law figures for one Jalali year (minimum wage, allowances, insurance)."""

    __tablename__ = "labor_law_packs"

    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    values: Mapped[dict[str, Any]] = jsonb_dict()
    source_ref: Mapped[str] = mapped_column(Text)
    effective_from: Mapped[date] = mapped_column(Date)
    reviewed_by: Mapped[str] = mapped_column(String(160))
    published_by: Mapped[str] = mapped_column(String(40))
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
