from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base


class StoredFile(Base):
    __tablename__ = "files"
    __table_args__ = (
        Index(
            "ix_files_scan_pending", "created_at", postgresql_where=text("scan_status = 'queued'")
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str | None] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(40))
    owner_user_id: Mapped[str | None] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(255))
    declared_type: Mapped[str] = mapped_column(String(120))
    content_type: Mapped[str] = mapped_column(String(120))
    declared_size: Mapped[int] = mapped_column(BigInteger, default=0)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(Text)
    scan_status: Mapped[str] = mapped_column(String(20), default="awaiting_upload")
    scan_engine: Mapped[str | None] = mapped_column(String(80))
    scan_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upload_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    retain_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purpose: Mapped[str | None] = mapped_column(String(80))
    # the encoding a text file arrived in (utf-8, utf-8-sig, utf-16le, utf-16be, windows-1256);
    # Core stores text as UTF-8
    source_encoding: Mapped[str | None] = mapped_column(String(20))
