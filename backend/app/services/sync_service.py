"""Metadata synchronization.

Walks the real USB filesystem and upserts ``files`` rows. Rows for entries
that no longer exist on the device are removed — *metadata only*; this
service never creates, modifies or deletes any actual file.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import DeviceNotRegistered, DeviceDisconnected
from app.models.entities import Device, FileMeta
from app.services.file_service import record_operation
from app.services.runtime import runtime
from app.services.trash_service import prune_missing_rows
from app.storage.types import DEVICE_READY

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def sync_metadata(db: Session) -> dict:
    """Full synchronize: device filesystem -> PostgreSQL metadata."""
    status = runtime.status()
    if status.state != DEVICE_READY:
        if status.state == "not_registered":
            raise DeviceNotRegistered(status.message)
        raise DeviceDisconnected(status.message)

    device, adapter = runtime.require_ready()
    started = time.monotonic()

    seen_paths: set[str] = set()
    indexed = 0
    cap = settings.sync_walk_cap

    for entry in adapter.walk(cap):
        rel = entry.relative_path
        seen_paths.add(rel)
        modified = entry.modified_at.replace(tzinfo=None) if entry.modified_at else None
        row = db.scalar(
            select(FileMeta).where(
                FileMeta.device_id == device.id, FileMeta.relative_path == rel
            )
        )
        if row is None:
            row = FileMeta(device_id=device.id, relative_path=rel)
            db.add(row)
        row.filename = entry.name
        row.extension = entry.extension
        row.mime_type = entry.mime_type
        row.file_size = entry.size
        row.is_dir = entry.is_dir
        row.modified_at = modified
        row.indexed_at = _utcnow()
        indexed += 1
        if indexed % 500 == 0:
            db.flush()

    # Remove metadata rows for files that no longer exist on the device.
    existing = db.scalars(
        select(FileMeta.relative_path).where(FileMeta.device_id == device.id)
    ).all()
    stale = [p for p in existing if p not in seen_paths]
    if stale:
        db.execute(
            delete(FileMeta).where(
                FileMeta.device_id == device.id, FileMeta.relative_path.in_(stale)
        )
        )

    removed_trash_rows = prune_missing_rows(db)

    # `device` is the runtime's immutable snapshot: persist via an explicit
    # UPDATE, then refresh the snapshot — never mutate ORM state here.
    now = _utcnow()
    values: dict = {"last_seen_at": now}
    try:
        values["total_capacity"] = adapter.disk_usage().total
    except OSError:
        pass
    db.execute(
        update(Device)
        .where(Device.id == device.id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    runtime.touch_last_seen(now)

    duration_ms = int((time.monotonic() - started) * 1000)
    record_operation(
        db,
        "sync",
        None,
        None,
        "completed",
        f"indexed={indexed} removed={len(stale)} trash_pruned={removed_trash_rows}",
    )
    return {
        "indexed": indexed,
        "removed": len(stale),
        "device_id": device.id,
        "duration_ms": duration_ms,
    }
