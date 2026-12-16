"""Tables every Resana product has: the transactional outbox and the consumer de-duplication log."""

from datetime import datetime
from typing import Any

from sqlalchemy import Index, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vaght_api.db import Base, utcnow


class OutboxEvent(Base):
    """Written in the same transaction as the change; the relay publishes it (handbook §6.7)."""

    __tablename__ = "outbox"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # CloudEvents id (evt_…)
    topic: Mapped[str] = mapped_column(String(120))  # e.g. vaght.thing or core.audit.ingest
    key: Mapped[str] = mapped_column(String(80))  # partition key = entity id
    payload: Mapped[bytes] = mapped_column(LargeBinary)  # structured CloudEvent JSON, ids only
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(default=None)
    # an audit entry that Core refused for good: 'deletion' (about erased data) or 'entry'
    refused: Mapped[str | None] = mapped_column(String(20), default=None)

    __table_args__ = (
        Index("ix_outbox_unpublished", "created_at", postgresql_where="published_at IS NULL"),
        Index("ix_outbox_refused", "refused", postgresql_where="refused IS NOT NULL"),
    )


class ProcessedEvent(Base):
    """``INSERT … ON CONFLICT DO NOTHING`` makes every consumer idempotent."""

    __tablename__ = "processed_events"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    consumer: Mapped[str] = mapped_column(String(80), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(default=utcnow)


class RateCounter(Base):
    """Fixed-window counters when no Valkey is configured (``ratelimit.PgLimiter``)."""

    __tablename__ = "rate_counters"

    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(primary_key=True)
    count: Mapped[int] = mapped_column(default=0)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
