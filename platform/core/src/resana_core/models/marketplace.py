from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, Timestamps, jsonb_dict, jsonb_list


class MarketJob(Timestamps, Base):
    __tablename__ = "market_jobs"
    __table_args__ = (
        UniqueConstraint("product", "external_id"),
        Index("ix_market_jobs_status_published", "status", "published_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    product: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(200))
    title_en: Mapped[str | None] = mapped_column(String(200))
    description_fa: Mapped[str] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(80))
    remote_type: Mapped[str | None] = mapped_column(String(20))
    employment_type: Mapped[str | None] = mapped_column(String(30))
    seniority: Mapped[str | None] = mapped_column(String(30))
    salary_min: Mapped[int | None] = mapped_column(BigInteger)
    salary_max: Mapped[int | None] = mapped_column(BigInteger)
    salary_visible: Mapped[bool] = mapped_column(default=False)
    skills: Mapped[list[str]] = jsonb_list()
    questions: Mapped[list[dict[str, Any]]] = jsonb_list()
    apply_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="published")
    search_text: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MarketApplication(Timestamps, Base):
    __tablename__ = "market_applications"
    __table_args__ = (UniqueConstraint("job_id", "user_id"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("market_jobs.id", ondelete="CASCADE"), index=True
    )
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    grant_id: Mapped[str] = mapped_column(String(40))
    applicant: Mapped[dict[str, Any]] = jsonb_dict()
    file_id: Mapped[str | None] = mapped_column(String(40))
    cover_letter: Mapped[str | None] = mapped_column(Text)
    answers: Mapped[list[dict[str, Any]]] = jsonb_list()
    status: Mapped[str] = mapped_column(String(20), default="submitted")
    timeline: Mapped[list[dict[str, Any]]] = jsonb_list()
    product_ref: Mapped[str | None] = mapped_column(String(80))
    source: Mapped[str] = mapped_column(
        String(40), default="marketplace", server_default="marketplace"
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HireRecord(Base):
    """A hire a product hands over to another (Kadr -> Pazira onboarding), sealed at rest."""

    __tablename__ = "hire_records"

    product: Mapped[str] = mapped_column(String(40), primary_key=True)
    ref_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(40), index=True)
    data_sealed: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Handoff(Base):
    """A document a user hands from one product to another (Pazira contract -> Kadr profile)."""

    __tablename__ = "handoffs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    from_product: Mapped[str] = mapped_column(String(40))
    to_product: Mapped[str] = mapped_column(String(40))
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    file_id: Mapped[str] = mapped_column(String(40))
    purpose: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
