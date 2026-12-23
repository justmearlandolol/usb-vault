"""File manager operations: listing, search, upload, copy/move/rename, delete.

All filesystem work is delegated to the storage adapter; this layer adds
validation, operation recording and metadata bookkeeping.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import BinaryIO, Iterable

from sqlalchemy.orm import Session

from app.core import security
from app.core.config import settings
from app.core.exceptions import PathValidationError, VaultError
from app.models.entities import Operation, TrashItem
from app.schemas.api import EntryOut, OperationResult
from app.services.runtime import runtime

logger = logging.getLogger(__name__)

# Sort keys — folders always sort before files within each key.
_SORT_KEYS = {
    "name": lambda e: e.name.casefold(),
    "size": lambda e: e.size,
    "modified": lambda e: e.modified_at.timestamp() if e.modified_at else 0.0,
    "type": lambda e: (e.extension or "", e.name.casefold()),
}
_VALID_ORDERS = {"asc", "desc"}

# Smart categories used by the sidebar views.
CATEGORY_EXTS: dict[str, set[str]] = {
    "images": {"jpg", "jpeg", "png", "gif", "webp", "bmp", "svg", "heic", "tif", "tiff"},
    "videos": {"mp4", "webm", "mkv", "avi", "mov", "m4v", "wmv"},
    "documents": {
        "pdf", "txt", "json", "csv", "md", "doc", "docx", "odt", "rtf",
        "xls", "xlsx", "ods", "csv", "ppt", "pptx", "odp",
    },
    "downloads": {
        "iso", "zip", "7z", "tar", "gz", "xz", "bz2", "rar",
        "deb", "rpm", "exe", "msi", "appimage", "sh", "run",
    },
}
VALID_CATEGORIES = set(CATEGORY_EXTS)

_SEARCH_RESULT_LIMIT = 500


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _entry_out(entry) -> EntryOut:
    return EntryOut(
        name=entry.name,
        path=entry.relative_path,
        is_dir=entry.is_dir,
        size=entry.size,
        modified_at=entry.modified_at,
        extension=entry.extension,
        mime_type=entry.mime_type,
        previewable=entry.previewable,
    )


def breadcrumbs_for(path: str) -> list[dict[str, str]]:
    crumbs = [{"name": "Home", "path": ""}]
    if path:
        acc = []
        for part in path.split("/"):
            acc.append(part)
            crumbs.append({"name": part, "path": "/".join(acc)})
    return crumbs


def _sorted_entries(entries, sort_by: str, order: str):
    """Folders first, then the requested key; ``order`` applies within groups."""
    key = _SORT_KEYS.get(sort_by, _SORT_KEYS["name"])
    reverse = order == "desc"
    folders = sorted((e for e in entries if e.is_dir), key=key, reverse=reverse)
    files = sorted((e for e in entries if not e.is_dir), key=key, reverse=reverse)
    return folders + files


def list_files(
    path: str = "",
    sort_by: str = "name",
    order: str = "asc",
    category: str | None = None,
) -> dict:
    _, adapter = runtime.require_ready()
    rel = security.normalize_relative_path(path)

    if category:
        if category not in VALID_CATEGORIES:
            raise PathValidationError("Unknown file category.")
        allowed = CATEGORY_EXTS[category]
        collected = []
        for entry in adapter.walk(settings.sync_walk_cap):
            if not entry.is_dir and (entry.extension or "") in allowed:
                collected.append(entry)
        entries = collected
        # category views are device-wide: breadcrumb shows the category root
        rel_for_breadcrumbs = ""
    else:
        entries = adapter.list_dir(rel)
        rel_for_breadcrumbs = rel

    if order not in _VALID_ORDERS:
        order = "asc"
    entries = _sorted_entries(entries, sort_by, order)

    parent = None
    if rel_for_breadcrumbs:
        parent = rel_for_breadcrumbs.rsplit("/", 1)[0] if "/" in rel_for_breadcrumbs else ""

    return {
        "path": rel_for_breadcrumbs,
        "parent": parent,
        "breadcrumbs": breadcrumbs_for(rel_for_breadcrumbs),
        "entries": [_entry_out(e) for e in entries],
        "sort_by": sort_by,
        "order": order,
        "total": len(entries),
    }


def overview() -> dict:
    """One filesystem walk producing recent files and category counts."""
    import heapq

    _, adapter = runtime.require_ready()
    # min-heap of (mtime, seq, entry) keeping the 8 newest entries
    heap: list[tuple[float, int, object]] = []
    seq = 0
    counts = {name: 0 for name in CATEGORY_EXTS}

    for entry in adapter.walk(settings.sync_walk_cap):
        if not entry.is_dir:
            ext = entry.extension or ""
            for cat, exts in CATEGORY_EXTS.items():
                if ext in exts:
                    counts[cat] += 1
        if entry.modified_at:
            key = entry.modified_at.timestamp()
            item = (key, seq, entry)
            seq += 1
            if len(heap) < 8:
                heapq.heappush(heap, item)
            elif key > heap[0][0]:
                heapq.heapreplace(heap, item)

    recent = [e for _, _, e in sorted(heap, key=lambda t: t[0], reverse=True)]
    return {
        "recent": [_entry_out(e) for e in recent],
        "categories": counts,
    }


def search_files(query: str) -> dict:
    _, adapter = runtime.require_ready()
    q = query.strip().casefold()
    if not q:
        return {"query": query, "results": [], "truncated": False}
    results: list[EntryOut] = []
    truncated = False
    for entry in adapter.walk(settings.sync_walk_cap):
        if q in entry.name.casefold():
            results.append(_entry_out(entry))
            if len(results) >= _SEARCH_RESULT_LIMIT:
                truncated = True
                break
    return {"query": query, "results": results, "truncated": truncated}


def get_metadata(path: str) -> dict:
    _, adapter = runtime.require_ready()
    entry = adapter.stat(path)
    data = _entry_out(entry).model_dump()
    data["modified_at"] = entry.modified_at
    return data


# --------------------------------------------------------------------------- #
# mutation helpers
# --------------------------------------------------------------------------- #
def record_operation(
    db: Session,
    operation_type: str,
    source_path: str | None,
    destination_path: str | None,
    status: str,
    error_message: str | None = None,
) -> Operation:
    op = Operation(
        operation_type=operation_type,
        source_path=source_path,
        destination_path=destination_path,
        status=status,
        error_message=(error_message or None) and error_message[:2000],
        completed_at=_utcnow() if status in ("completed", "failed") else None,
    )
    db.add(op)
    db.commit()
    return op


def _batch(
    db: Session,
    operation_type: str,
    paths: Iterable[str],
    action,
    destination: str | None = None,
) -> list[OperationResult]:
    results: list[OperationResult] = []
    for p in paths:
        try:
            rel = security.normalize_relative_path(p)
            if not rel:
                raise PathValidationError("The storage root cannot be processed.")
            action(rel)
            record_operation(db, operation_type, rel, destination, "completed")
            results.append(OperationResult(path=rel, ok=True))
        except VaultError as exc:
            results.append(OperationResult(path=p, ok=False, error=exc.message))
            record_operation(db, operation_type, p, destination, "failed", exc.message)
        except Exception:  # noqa: BLE001 - never leak internals to the client
            logger.exception("operation %s failed", operation_type)
            message = "Unexpected error while processing this item."
            results.append(OperationResult(path=p, ok=False, error=message))
            record_operation(db, operation_type, p, destination, "failed", message)
    return results


def copy_items(db: Session, paths: list[str], destination: str) -> list[OperationResult]:
    _, adapter = runtime.require_writable()
    dest = security.normalize_relative_path(destination)
    return _batch(db, "copy", paths, lambda rel: adapter.copy(rel, dest), destination=dest)


def move_items(db: Session, paths: list[str], destination: str) -> list[OperationResult]:
    _, adapter = runtime.require_writable()
    dest = security.normalize_relative_path(destination)
    return _batch(db, "move", paths, lambda rel: adapter.move(rel, dest), destination=dest)


def rename_item(db: Session, path: str, new_name: str) -> EntryOut:
    _, adapter = runtime.require_writable()
    rel = security.normalize_relative_path(path)
    entry = adapter.rename(rel, new_name)
    record_operation(db, "rename", rel, entry.relative_path, "completed")
    return _entry_out(entry)


def create_folder(db: Session, parent: str, name: str) -> EntryOut:
    _, adapter = runtime.require_writable()
    parent_rel = security.normalize_relative_path(parent)
    full = security.join_relative(parent_rel, name)
    entry = adapter.mkdir(full)
    record_operation(db, "mkdir", full, None, "completed")
    return _entry_out(entry)


def delete_items(db: Session, paths: list[str]) -> list[OperationResult]:
    """Move items to the on-USB recycle bin (never a permanent delete)."""
    _, adapter = runtime.require_writable()

    def _trash(rel: str) -> None:
        entry = adapter.stat(rel)
        trash_rel = adapter.send_to_trash(rel, settings.trash_dir_name)
        db.add(
            TrashItem(
                original_path=rel,
                trash_path=trash_rel,
                filename=entry.name,
                file_size=entry.size,
                is_dir=entry.is_dir,
                deleted_at=_utcnow(),
            )
        )
        db.commit()

    return _batch(db, "delete", paths, _trash, destination=settings.trash_dir_name)


def upload_files(
    db: Session,
    destination: str,
    files: list[tuple[str, BinaryIO, int | None]],
    overwrite: bool = False,
) -> list[EntryOut]:
    """``files`` is a list of (filename, byte stream, declared size)."""
    _, adapter = runtime.require_writable()
    dest = security.normalize_relative_path(destination)
    saved: list[EntryOut] = []
    for filename, stream, declared_size in files:
        # Browsers may submit a full client-side path; keep only the basename.
        safe_name = filename.replace("\\", "/").split("/")[-1].strip()
        if not safe_name:
            raise PathValidationError("Upload filename is invalid.")
        try:
            entry = adapter.save_upload(
                dest,
                safe_name,
                stream,
                declared_size=declared_size,
                max_bytes=settings.max_upload_bytes,
                overwrite=overwrite,
            )
        except VaultError as exc:
            record_operation(db, "upload", safe_name, dest, "failed", exc.message)
            raise
        record_operation(db, "upload", entry.relative_path, dest, "completed")
        saved.append(_entry_out(entry))
    return saved
