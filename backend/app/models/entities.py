"""Relational schema.

PostgreSQL stores *metadata only*: device registration, indexed file metadata,
operation records and recycle-bin records. File contents always live on the
USB device itself.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Device(Base):
    """A registered USB storage volume."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    volume_identifier: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    device_name: Mapped[str] = mapped_column(String(255), default="USB Storage")
    mount_path: Mapped[str] = mapped_column(Text, nullable=False)
    filesystem_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    total_capacity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Data-protection safety mode: NEW devices always start read-only;
    # write access only after explicit user activation (see Settings).
    write_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    files: Mapped[list["FileMeta"]] = relationship(
        back_populates="device", cascade="all, delete-orphan", passive_deletes=True
    )


class FileMeta(Base):
    """Indexed metadata for one file or folder on the device."""

    __tablename__ = "files"
    __table_args__ = (
        UniqueConstraint("device_id", "relative_path", name="uq_files_device_path"),
        Index("ix_files_device_filename", "device_id", "filename"),
        Index("ix_files_device_ext", "device_id", "extension"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    extension: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)
    is_dir: Mapped[bool] = mapped_column(Boolean, default=False)
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    device: Mapped[Device] = relationship(back_populates="files")


class Operation(Base):
    """Audit record for file operations."""

    __tablename__ = "operations"
    __table_args__ = (Index("ix_operations_type_created", "operation_type", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|completed|failed
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TrashItem(Base):
    """An item moved to the on-USB recycle bin."""

    __tablename__ = "trash_items"
    __table_args__ = (Index("ix_trash_original_path", "original_path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    original_path: Mapped[str] = mapped_column(Text, nullable=False)
    trash_path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    filename: Mapped[str] = mapped_column(String(255), default="")
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)
    is_dir: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
