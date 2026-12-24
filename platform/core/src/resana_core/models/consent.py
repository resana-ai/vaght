from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, jsonb_dict, jsonb_list


class Grant(Base):
    __tablename__ = "grants"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[str | None] = mapped_column(String(40), index=True)
    contact_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    # the product's own reference for the subject (``hire:fori:<id>``), beside the contact
    subject_ref: Mapped[str | None] = mapped_column(String(160))
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(40))
    purpose: Mapped[str] = mapped_column(String(40))
    resource: Mapped[str | None] = mapped_column(String(80))
    scope: Mapped[list[str]] = jsonb_list()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DsrRequest(Base):
    """A data-subject request. ``status``: ``open`` (waiting for products), ``completed``,
    ``scheduled`` (an account deletion waiting out its grace window until ``erase_after``),
    ``cancelled`` or ``blocked`` (the person is an org's only owner)."""

    __tablename__ = "dsr_requests"
    __table_args__ = (
        Index("ix_dsr_requests_due", "erase_after", postgresql_where=text("status = 'scheduled'")),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[str | None] = mapped_column(String(40), index=True)
    contact_hash: Mapped[str] = mapped_column(String(64), index=True)
    subject: Mapped[dict[str, Any]] = jsonb_dict()
    status: Mapped[str] = mapped_column(String(20), default="open")
    expected_products: Mapped[list[str]] = jsonb_list()
    results: Mapped[dict[str, Any]] = jsonb_dict()
    export_file_id: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erase_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
