"""Process-wide runtime state: the registered device and its adapter.

The runtime never assumes a previously registered mount path still points at
the same USB device — every status computation re-verifies volume identity.
"""
from __future__ import annotations

import threading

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


class VaultRuntime:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._adapter: StorageAdapter | None = None
        self._device: Device | None = None

    # ----- lifecycle ----------------------------------------------------- #
    def attach(self, device: Device, adapter: StorageAdapter | None = None) -> None:
        with self._lock:
            self._device = device
            self._adapter = adapter or LocalStorageAdapter(
                device.mount_path, trash_dir_name=settings.trash_dir_name
            )

    def detach(self) -> None:
        with self._lock:
            self._device = None
            self._adapter = None

    @property
    def device(self) -> Device | None:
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

    def require_ready(self) -> tuple[Device, StorageAdapter]:
        """Return (device, adapter) only when the device is verified ready."""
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

    def require_writable(self) -> tuple[Device, StorageAdapter]:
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
