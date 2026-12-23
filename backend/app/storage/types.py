"""Value objects shared by the storage layer."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class DiskUsage:
    total: int
    used: int
    free: int

    @property
    def percent_used(self) -> float:
        if self.total <= 0:
            return 0.0
        return round((self.used / self.total) * 100.0, 2)


@dataclass(frozen=True, slots=True)
class VolumeIdentity:
    """Stable identifiers used to prove a reconnected device is the same one."""

    volume_identifier: str  # e.g. UUID / volume serial
    filesystem_type: str | None = None
    device_number: int | None = None  # OS-level st_dev / drive serial (informational)

    def matches(self, other: "VolumeIdentity | None") -> bool:
        if other is None:
            return False
        return self.volume_identifier == other.volume_identifier


@dataclass(frozen=True, slots=True)
class EntryInfo:
    name: str
    relative_path: str
    is_dir: bool
    size: int
    modified_at: datetime | None
    extension: str | None = None
    mime_type: str | None = None
    previewable: bool = False


@dataclass(frozen=True, slots=True)
class FsStats:
    file_count: int
    folder_count: int
    truncated: bool = False


DEVICE_READY = "ready"
DEVICE_DISCONNECTED = "disconnected"
DEVICE_IDENTITY_MISMATCH = "identity_mismatch"
DEVICE_NOT_REGISTERED = "not_registered"
DEVICE_ERROR = "error"


@dataclass(slots=True)
class DeviceStatus:
    state: str
    message: str
    registered: bool = False
    device_name: str | None = None
    mount_path: str | None = None
    volume_identifier: str | None = None
    filesystem_type: str | None = None
    identity_matches: bool | None = None
    usage: DiskUsage | None = None
    last_seen_at: datetime | None = None
    # False = read-only safety mode (default for newly registered devices)
    write_enabled: bool | None = None
    extra: dict = field(default_factory=dict)
