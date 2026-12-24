"""The Resana talent network: profiles people choose to make discoverable, contact requests."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, Timestamps

VISIBLE_FIELDS = (
    "name",
    "headline",
    "city",
    "remote_ok",
    "experience_years",
    "skills",
    "industries",
    "summary",
)


class NetworkProfile(Timestamps, Base):
    __tablename__ = "network_profiles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    headline: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(120))
    remote_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    experience_years: Mapped[int | None] = mapped_column(Integer)
    skills: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)
    industries: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)
    summary: Mapped[str | None] = mapped_column(Text)
    visible_fields: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    discoverable: Mapped[bool] = mapped_column(Boolean, default=False)
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    visibility_version: Mapped[int] = mapped_column(Integer, default=1)


class ContactRequest(Base):
    __tablename__ = "contact_requests"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    product: Mapped[str] = mapped_column(String(40))
    profile_id: Mapped[str] = mapped_column(
        ForeignKey("network_profiles.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str | None] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContactGrant(Base):
    __tablename__ = "contact_grants"
    __table_args__ = (UniqueConstraint("org_id", "profile_id"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    profile_id: Mapped[str] = mapped_column(
        ForeignKey("network_profiles.id", ondelete="CASCADE"), index=True
    )
    request_id: Mapped[str | None] = mapped_column(String(40))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
