"""Device registration, status and storage statistics."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shutil

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import DeviceNotRegistered, PathValidationError, VaultError
from app.models.entities import Device
from app.services.runtime import runtime
from app.storage.identity import get_volume_identity
from app.storage.types import DEVICE_READY, DeviceStatus


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def register_device(
    db: Session, mount_path: str, device_name: str | None = None
) -> Device:
    """Register (or re-register) the USB storage volume.

    Validates that the path exists, computes a fresh volume identity and
    stores it. Never formats, partitions or otherwise modifies the device.
    """
    raw = Path(mount_path).expanduser()
    if not raw.is_absolute():
        # Allow Windows drive-relative input like "E:" to be rejected clearly
        # only if it does not resolve to an existing directory.
        if not raw.exists():
            raise PathValidationError(
                "Mount path must be an absolute path to the plugged-in USB drive."
            )
    if not raw.exists():
        raise PathValidationError(
            "Mount path does not exist. Make sure the USB drive is plugged in and mounted."
        )
    if not raw.is_dir():
        raise PathValidationError("Mount path must be a folder (the USB mount point).")

    try:
        root = raw.resolve(strict=True)
    except OSError as exc:
        raise PathValidationError("Mount path is not accessible.") from exc

    identity = get_volume_identity(root)
    now = _utcnow()

    device = db.scalar(
        select(Device).where(Device.volume_identifier == identity.volume_identifier)
    )
    if device is None:
        # Data protection: a NEW device always starts in read-only mode.
        # Write access requires explicit activation (set_write_mode).
        device = Device(
            volume_identifier=identity.volume_identifier,
            device_name=(device_name or root.name or "USB Storage")[:255],
            mount_path=str(root),
            filesystem_type=identity.filesystem_type,
            write_enabled=False,
            registered_at=now,
        )
        db.add(device)
    else:
        # Re-registering an existing device preserves its activation state —
        # it never silently enables or disables writes.
        device.mount_path = str(root)
        device.device_name = (device_name or device.device_name or "USB Storage")[:255]
        device.filesystem_type = identity.filesystem_type or device.filesystem_type
    device.last_seen_at = now
    device.is_active = True

    # Only one active registration at a time.
    db.execute(
        update(Device)
        .where(Device.id != device.id, Device.is_active.is_(True))
        .values(is_active=False)
    )
    db.commit()
    db.refresh(device)

    try:
        device.total_capacity = int(shutil.disk_usage(root).total)
        db.commit()
    except OSError:
        pass

    runtime.attach(device)
    return device


def load_active_device(db: Session) -> Device | None:
    """Startup hook: attach the previously registered device, if any."""
    device = db.scalar(
        select(Device).where(Device.is_active.is_(True)).order_by(Device.id.desc()).limit(1)
    )
    if device is not None:
        runtime.attach(device)
    return device


def get_status(db: Session) -> DeviceStatus:
    status = runtime.status()
    if status.state == DEVICE_READY:
        device = runtime.device
        if device is not None and device.id is not None:
            now = _utcnow()
            # Detached-instance-safe persistence: update the in-memory view
            # first, then write through with synchronize_session=False — a
            # session-synced ORM UPDATE would expire attributes on the
            # runtime's instance and break later detached access.
            device.last_seen_at = now
            db.execute(
                update(Device)
                .where(Device.id == device.id)
                .values(last_seen_at=now)
                .execution_options(synchronize_session=False)
            )
            db.commit()
            status.last_seen_at = now
    return status


def set_write_mode(db: Session, enabled: bool) -> dict:
    """Explicitly activate or revoke write access (global read-only toggle).

    Only the *enabled* direction is an activation; both directions are
    persisted so the chosen safety mode survives restarts.
    """
    device = runtime.device
    if device is None or device.id is None:
        raise DeviceNotRegistered("No USB device has been registered yet.")
    enabled = bool(enabled)
    # The runtime may hold a detached instance: update the in-memory view for
    # immediate enforcement, and persist with an explicit UPDATE statement
    # (synchronize_session=False — see get_status for why).
    device.write_enabled = enabled
    db.execute(
        update(Device)
        .where(Device.id == device.id)
        .values(write_enabled=enabled)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    status = runtime.status()
    return {
        "write_enabled": enabled,
        "read_only": not enabled,
        "state": status.state,
        "message": status.message,
    }


def get_storage(db: Session) -> dict:
    """Real filesystem statistics for the dashboard."""
    device, adapter = runtime.require_ready()
    usage = adapter.disk_usage()
    stats = adapter.fs_stats(settings.sync_walk_cap)
    return {
        "device_name": device.device_name,
        "mount_path": device.mount_path,
        "filesystem_type": device.filesystem_type,
        "usage": {
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "percent_used": usage.percent_used,
        },
        "file_count": stats.file_count,
        "folder_count": stats.folder_count,
        "counts_truncated": stats.truncated,
        "state": DEVICE_READY,
    }


def ensure_ready_or_raise() -> None:
    status = runtime.status()
    if status.state != DEVICE_READY:
        raise VaultError(status.message, code=status.state, status_code=503)
