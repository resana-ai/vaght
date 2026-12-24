from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, Timestamps, jsonb_dict, jsonb_list


class OutboxEvent(Base):
    __tablename__ = "outbox"
    __table_args__ = (
        Index("ix_outbox_pending", "id", postgresql_where=text("published_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String(120))
    key: Mapped[str] = mapped_column(String(160))
    payload: Mapped[dict[str, Any]] = jsonb_dict()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_org_at", "org_id", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[str | None] = mapped_column(String(40))
    product: Mapped[str] = mapped_column(String(40))
    actor: Mapped[dict[str, Any]] = jsonb_dict()
    action: Mapped[str] = mapped_column(String(120))
    subject: Mapped[str | None] = mapped_column(String(200))
    meta: Mapped[dict[str, Any]] = jsonb_dict()
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class IdempotencyRecord(Base):
    __tablename__ = "idempotency"

    scope: Mapped[str] = mapped_column(String(120), primary_key=True)
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict[str, Any]] = jsonb_dict()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # SHA-256 of the canonical request the key first came with (None: stored before 0018)
    request_hash: Mapped[str | None] = mapped_column(String(64))
    # "running" while the first request is being answered, "done" once its answer is stored
    state: Mapped[str] = mapped_column(String(10), default="done", server_default="done")


class Product(Timestamps, Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name_fa: Mapped[str] = mapped_column(String(80))
    name_en: Mapped[str] = mapped_column(String(80))
    app_url: Mapped[str | None] = mapped_column(Text)
    service_client_id: Mapped[str] = mapped_column(String(80))
    scopes: Mapped[list[dict[str, Any]]] = jsonb_list()
    agent_scopes: Mapped[list[str]] = jsonb_list()
    roles: Mapped[list[str]] = jsonb_list()
    webhook_events: Mapped[list[str]] = jsonb_list()
    event_topics: Mapped[list[str]] = jsonb_list()
    status_map: Mapped[dict[str, str]] = jsonb_dict()
    limits: Mapped[dict[str, dict[str, str]]] = jsonb_dict()
    dsr: Mapped[bool] = mapped_column(default=True)
    summary: Mapped[dict[str, str]] = jsonb_dict()
    api_url: Mapped[str | None] = mapped_column(Text)
    mcp: Mapped[dict[str, Any]] = jsonb_dict()
    events: Mapped[dict[str, list[str]]] = jsonb_dict()
    tools: Mapped[dict[str, str]] = jsonb_dict()
    agents: Mapped[list[dict[str, Any]]] = jsonb_list()
    manifest: Mapped[dict[str, Any]] = jsonb_dict()
    manifest_digest: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(10), default="api", server_default="api")


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    consumer: Mapped[str] = mapped_column(String(60), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
