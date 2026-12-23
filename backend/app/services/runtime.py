"""Process-wide runtime state: the registered device and its adapter.

The runtime never assumes a previously registered mount path still points at
the same USB device — every status computation re-verifies volume identity.

Session-safety: the runtime stores an **immutable** :class:`DeviceSnapshot`
(a frozen dataclass of plain scalar values), never a live SQLAlchemy ORM
instance.  Snapshots are taken while the owning session is still active, so
session close/rollback/expiration can never surface a
``DetachedInstanceError`` from ``status()``.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from datetime import datetime

from app.core.config import settings
from app.core.exceptions import (
    DeviceDisconnected,
    DeviceNotRegistered,
    ReadOnlyMode,
)
from app.models.entities import Device
from app.storage.adapter import StorageAdapter
from app.storage.local import LocalStorageAdapter
from app.storage.types import (
    DEVICE_DISCONNECTED,
    DEVICE_IDENTITY_MISMATCH,
    DEVICE_NOT_REGISTERED,
    DEVICE_READY,
    DeviceStatus,
)


@dataclass(frozen=True, slots=True)
class DeviceSnapshot:
    """Immutable copy of the ``devices`` row's scalar values.

    Built from an ORM instance exactly once, while its session is active.
    After that the runtime only ever reads plain Python values — no lazy
    loads, no session, no detached-instance hazards.
    """

    id: int | None
    volume_identifier: str
    device_name: str
    mount_path: str
    filesystem_type: str | None = None
    total_capacity: int | None = None
    write_enabled: bool = False
    last_seen_at: datetime | None = None

    @classmethod
    def from_device(cls, device: Device) -> "DeviceSnapshot":
        """Copy scalars out of an ORM instance (call while session is active).

        ``id`` may be None only for transient instances used in DB-less unit
        tests; real registrations persist the row before attaching.
        """
        return cls(
            id=device.id,
            volume_identifier=device.volume_identifier,
            device_name=device.device_name,
            mount_path=device.mount_path,
            filesystem_type=device.filesystem_type,
            total_capacity=device.total_capacity,
            write_enabled=bool(device.write_enabled),
            last_seen_at=device.last_seen_at,
        )


class VaultRuntime:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._adapter: StorageAdapter | None = None
        self._device: DeviceSnapshot | None = None

    # ----- lifecycle ----------------------------------------------------- #
    def attach(
        self, device: Device | DeviceSnapshot, adapter: StorageAdapter | None = None
    ) -> None:
        """Register the device. ORM instances are converted to an immutable
        snapshot immediately, while their session is guaranteed active."""
        with self._lock:
            snapshot = (
                device if isinstance(device, DeviceSnapshot)
                else DeviceSnapshot.from_device(device)
            )
            self._device = snapshot
            self._adapter = adapter or LocalStorageAdapter(
                snapshot.mount_path, trash_dir_name=settings.trash_dir_name
            )

    def detach(self) -> None:
        with self._lock:
            self._device = None
            self._adapter = None

    def set_write_enabled(self, enabled: bool) -> None:
        """Update the in-memory write flag (after the DB write succeeded)."""
        with self._lock:
            if self._device is not None:
                self._device = replace(self._device, write_enabled=bool(enabled))

    def touch_last_seen(self, when: datetime) -> None:
        """Update the in-memory last-seen timestamp (after the DB write)."""
        with self._lock:
            if self._device is not None:
                self._device = replace(self._device, last_seen_at=when)

    @property
    def device(self) -> DeviceSnapshot | None:
        with self._lock:
            return self._device

    @property
    def adapter(self) -> StorageAdapter:
        with self._lock:
            if self._adapter is None:
                raise DeviceNotRegistered("No USB device has been registered yet.")
            return self._adapter

    def has_device(self) -> bool:
        with self._lock:
            return self._device is not None

    # ----- status -------------------------------------------------------- #
    def status(self, usage=None) -> DeviceStatus:
        """Compute the live device status (never trusts stale registration)."""
        with self._lock:
            device = self._device
            adapter = self._adapter

        if device is None or adapter is None:
            return DeviceStatus(
                state=DEVICE_NOT_REGISTERED,
                message="No USB device registered. Open Settings to register your USB drive.",
                registered=False,
            )

        if not adapter.probe():
            return DeviceStatus(
                state=DEVICE_DISCONNECTED,
                message="USB device is not accessible. Check that it is plugged in and mounted.",
                registered=True,
                device_name=device.device_name,
                mount_path=device.mount_path,
                volume_identifier=device.volume_identifier,
                filesystem_type=device.filesystem_type,
                identity_matches=None,
                last_seen_at=device.last_seen_at,
                write_enabled=bool(device.write_enabled),
            )

        current_identity = adapter.volume_identity()
        if current_identity.volume_identifier != device.volume_identifier:
            return DeviceStatus(
                state=DEVICE_IDENTITY_MISMATCH,
                message=(
                    "The storage at the registered path is not the same device. "
                    "Re-register the USB drive in Settings."
                ),
                registered=True,
                device_name=device.device_name,
                mount_path=device.mount_path,
                volume_identifier=device.volume_identifier,
                filesystem_type=device.filesystem_type,
                identity_matches=False,
                last_seen_at=device.last_seen_at,
                write_enabled=bool(device.write_enabled),
            )

        if usage is None:
            try:
                usage = adapter.disk_usage()
            except OSError:
                usage = None

        return DeviceStatus(
            state=DEVICE_READY,
            message="USB device connected.",
            registered=True,
            device_name=device.device_name,
            mount_path=device.mount_path,
            volume_identifier=device.volume_identifier,
            filesystem_type=device.filesystem_type or current_identity.filesystem_type,
            identity_matches=True,
            usage=usage,
            last_seen_at=device.last_seen_at,
            write_enabled=bool(device.write_enabled),
        )

    def require_ready(self) -> tuple[DeviceSnapshot, StorageAdapter]:
        """Return (device snapshot, adapter) only when the device is verified ready."""
        status = self.status()
        if status.state == DEVICE_NOT_REGISTERED:
            raise DeviceNotRegistered(status.message)
        if status.state == DEVICE_DISCONNECTED:
            raise DeviceDisconnected(status.message)
        if status.state == DEVICE_IDENTITY_MISMATCH:
            from app.core.exceptions import DeviceIdentityMismatch

            raise DeviceIdentityMismatch(status.message)
        device = self.device
        adapter = self._adapter if device else None
        if device is None or adapter is None:  # pragma: no cover - defensive
            raise DeviceNotRegistered("No USB device has been registered yet.")
        return device, adapter

    def require_writable(self) -> tuple[DeviceSnapshot, StorageAdapter]:
        """Gate for EVERY filesystem mutation.

        Order matters: the device must be online and identity-verified
        first (``require_ready``), and write access must have been
        explicitly activated. Read-only mode is enforced here, in the
        backend — hiding frontend buttons is never sufficient.
        """
        device, adapter = self.require_ready()
        if not device.write_enabled:
            raise ReadOnlyMode(
                "Read-only mode is active. Enable write access in Settings to modify files."
            )
        return device, adapter


runtime = VaultRuntime()
