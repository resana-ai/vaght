from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, Timestamps, jsonb_dict, jsonb_list


class CalendarEvent(Timestamps, Base):
    __tablename__ = "calendar_events"
    __table_args__ = (Index("ix_calendar_events_range", "starts_at", "ends_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(40))
    uid: Mapped[str] = mapped_column(String(120), unique=True)
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    organizer_user_id: Mapped[str | None] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    meeting_url: Mapped[str | None] = mapped_column(Text)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(40), default="Asia/Tehran")
    attendee_user_ids: Mapped[list[str]] = jsonb_list()
    external_attendees: Mapped[list[dict[str, Any]]] = jsonb_list()
    status: Mapped[str] = mapped_column(String(20), default="confirmed")
    source_ref: Mapped[str | None] = mapped_column(String(120))
    google_event_ids: Mapped[dict[str, str]] = jsonb_dict()


class Availability(Base):
    __tablename__ = "availability"

    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    timezone: Mapped[str] = mapped_column(String(40), default="Asia/Tehran")
    weekly: Mapped[dict[str, list[list[str]]]] = jsonb_dict()
    time_off: Mapped[list[dict[str, str]]] = jsonb_list()
    feed_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
