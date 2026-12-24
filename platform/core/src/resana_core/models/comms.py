from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, jsonb_dict, jsonb_list


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index(
            "ix_messages_due",
            "next_attempt_at",
            postgresql_where=text("status IN ('queued', 'retrying')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str | None] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(40))
    direction: Mapped[str] = mapped_column(
        String(10), default="outbound", server_default="outbound"
    )
    channel: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str | None] = mapped_column(String(40))
    ref: Mapped[str | None] = mapped_column(String(120), index=True)
    recipient: Mapped[str | None] = mapped_column(Text)
    recipient_hash: Mapped[str] = mapped_column(String(64), index=True)
    recipient_name: Mapped[str | None] = mapped_column(String(160))
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    html: Mapped[str | None] = mapped_column(Text)
    locale: Mapped[str] = mapped_column(String(5), default="en")
    attachments: Mapped[list[dict[str, str]]] = jsonb_list()
    reply_ref: Mapped[str | None] = mapped_column(String(200))
    reply_token: Mapped[str] = mapped_column(String(40), unique=True)
    transactional: Mapped[bool] = mapped_column(Boolean, default=True)
    retain_recipient: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(String(40))
    provider_ref: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    # SHA-256 of what the key names (comms.fingerprint): a key reused for another message is
    # refused rather than answered with the first one
    idempotency_hash: Mapped[str | None] = mapped_column(String(64))
    from_address: Mapped[str | None] = mapped_column(String(320))
    from_name: Mapped[str | None] = mapped_column(String(200))
    headers: Mapped[dict[str, str]] = jsonb_dict()
    buttons: Mapped[list[list[dict[str, str]]]] = jsonb_list()
    # a bot reply's own sendMessage parameters: reply_markup (inline keyboard, one-time reply
    # keyboard or its removal) and reply_to_message_id (the chat's message it answers)
    bot_params: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # the notification (POST /notifications) this message carries, and who it is for as a
    # reference (``user:<id>`` or the product's subject ref; never a phone or e-mail)
    notification_id: Mapped[str | None] = mapped_column(String(40), index=True)
    recipient_ref: Mapped[str | None] = mapped_column(String(120))
    # its place in the notification's failover chain (None: not part of one); a later channel
    # waits as "standby" until the one before it fails
    failover_rank: Mapped[int | None] = mapped_column(Integer)
    failure_reason: Mapped[str | None] = mapped_column(String(40))
    segments: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    sequence_id: Mapped[str | None] = mapped_column(String(40), index=True)
    enrollment_id: Mapped[str | None] = mapped_column(String(40), index=True)
    enrollment_ref: Mapped[str | None] = mapped_column(String(120))
    step: Mapped[int | None] = mapped_column(Integer)
    reply_to_message_id: Mapped[str | None] = mapped_column(String(40), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str | None] = mapped_column(String(40))
    user_id: Mapped[str] = mapped_column(String(40))
    product: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    email_kinds: Mapped[list[str]] = jsonb_list()
    quiet_hours: Mapped[dict[str, str]] = jsonb_dict()
    digest: Mapped[str] = mapped_column(String(10), default="off")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InboundAddress(Base):
    __tablename__ = "inbound_addresses"

    local_part: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InboundEmail(Base):
    __tablename__ = "inbound_emails"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    org_id: Mapped[str | None] = mapped_column(String(40), index=True)
    product: Mapped[str | None] = mapped_column(String(40))
    sender_hash: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str | None] = mapped_column(Text)
    message_id_header: Mapped[str | None] = mapped_column(Text, unique=True)
    file_ids: Mapped[list[str]] = jsonb_list()
    status: Mapped[str] = mapped_column(String(20))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
