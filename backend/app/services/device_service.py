"""Device registration, status and storage statistics."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shutil

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import PathValidationError, VaultError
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
        device = Device(
            volume_identifier=identity.volume_identifier,
            device_name=(device_name or root.name or "USB Storage")[:255],
            mount_path=str(root),
            filesystem_type=identity.filesystem_type,
            registered_at=now,
        )
        db.add(device)
    else:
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
        if device is not None:
            device.last_seen_at = _utcnow()
            db.commit()
            status.last_seen_at = device.last_seen_at
    return status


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
