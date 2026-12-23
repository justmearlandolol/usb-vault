"""Recycle bin: listing, restore, permanent deletion.

The physical bin is a dedicated folder inside the USB storage; this service
keeps the ``trash_items`` metadata table in step with it. Metadata is never
removed just because the device is unavailable.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import settings
from app.core.exceptions import (
    DeviceNotRegistered,
    PathNotFoundError,
    PathValidationError,
)
from app.models.entities import TrashItem
from app.schemas.api import TrashItemOut
from app.services.file_service import record_operation
from app.services.runtime import runtime


def _item_exists(adapter, trash_path: str) -> bool:
    try:
        rel = security.normalize_relative_path(trash_path)
        first = rel.split("/", 1)[0] if rel else ""
        if first != settings.trash_dir_name:
            return False
        security.resolve_within_root(adapter.root, rel, must_exist=True)
        return True
    except Exception:  # noqa: BLE001 - existence probe only
        return False


def list_trash(db: Session) -> list[TrashItemOut]:
    if not runtime.has_device():
        raise DeviceNotRegistered("No USB device has been registered yet.")
    adapter = runtime.adapter  # metadata listing must not require the device online
    try:
        online = adapter.probe()
    except Exception:  # noqa: BLE001
        online = False

    rows = db.scalars(select(TrashItem).order_by(TrashItem.deleted_at.desc())).all()
    items: list[TrashItemOut] = []
    for row in rows:
        exists = _item_exists(adapter, row.trash_path)
        if online and not exists:
            continue  # removed externally while online; sync prunes the row
        items.append(
            TrashItemOut(
                id=row.id,
                original_path=row.original_path,
                trash_path=row.trash_path,
                filename=row.filename,
                file_size=row.file_size,
                is_dir=row.is_dir,
                deleted_at=row.deleted_at,
            )
        )
    return items


def restore_item(db: Session, trash_path: str) -> dict:
    device, adapter = runtime.require_writable()
    rel = security.normalize_relative_path(trash_path)
    row = db.scalar(select(TrashItem).where(TrashItem.trash_path == rel))
    if row is None:
        raise PathNotFoundError("This item is not in the recycle bin.")
    entry = adapter.restore_from_trash(row.trash_path, row.original_path)
    db.delete(row)
    record_operation(db, "restore", row.trash_path, row.original_path, "completed")
    return {
        "restored_path": entry.relative_path,
        "name": entry.name,
        "size": entry.size,
        "is_dir": entry.is_dir,
    }


def purge_items(db: Session, paths: list[str], confirm: bool) -> list[dict]:
    """Permanently destroy items. Requires explicit confirmation."""
    if not confirm:
        raise PathValidationError(
            "Permanent deletion requires explicit confirmation (confirm=true)."
        )
    _, adapter = runtime.require_writable()
    results: list[dict] = []
    for p in paths:
        rel = security.normalize_relative_path(p)
        first = rel.split("/", 1)[0] if rel else ""
        if first != settings.trash_dir_name:
            results.append(
                {"path": p, "ok": False, "error": "Only recycle bin items can be permanently deleted."}
            )
            record_operation(db, "purge", p, None, "failed", "not a recycle bin item")
            continue
        row = db.scalar(select(TrashItem).where(TrashItem.trash_path == rel))
        try:
            adapter.purge(rel)
            if row is not None:
                db.delete(row)
                db.commit()
            record_operation(db, "purge", rel, None, "completed")
            results.append({"path": rel, "ok": True, "error": None})
        except Exception as exc:  # noqa: BLE001
            message = getattr(exc, "message", None) or "Permanent deletion failed."
            db.commit()
            record_operation(db, "purge", rel, None, "failed", message)
            results.append({"path": rel, "ok": False, "error": message})
    return results


def prune_missing_rows(db: Session) -> int:
    """Sync helper: drop trash rows whose physical item no longer exists.

    Only called while the device is verified online. Never touches files.
    """
    adapter = runtime.adapter
    rows = db.scalars(select(TrashItem)).all()
    removed = 0
    for row in rows:
        if not _item_exists(adapter, row.trash_path):
            db.delete(row)
            removed += 1
    if removed:
        db.commit()
    return removed
