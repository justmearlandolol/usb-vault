"""Mock storage adapter contract test.

Proves the backend only depends on the StorageAdapter interface: a mock
implementation drives the runtime without touching a real filesystem.
"""
from __future__ import annotations

from pathlib import Path
from typing import BinaryIO

from app.models.entities import Device
from app.services.runtime import VaultRuntime
from app.storage.adapter import StorageAdapter
from app.storage.types import DEVICE_READY, DiskUsage, EntryInfo, FsStats, VolumeIdentity


class MockStorageAdapter(StorageAdapter):
    """In-memory adapter — no real filesystem access at all."""

    def __init__(self, volume_id: str = "uuid:mock-volume"):
        self._root = Path("/mock/usb")
        self._volume = VolumeIdentity(volume_identifier=volume_id, filesystem_type="mockfs")
        self.entries: dict[str, EntryInfo] = {}
        self.probe_result = True
        self.calls: list[str] = []

    @property
    def root(self) -> Path:
        return self._root

    def probe(self) -> bool:
        self.calls.append("probe")
        return self.probe_result

    def volume_identity(self) -> VolumeIdentity:
        return self._volume

    def disk_usage(self) -> DiskUsage:
        return DiskUsage(total=1000, used=400, free=600)

    def list_dir(self, relative: str) -> list[EntryInfo]:
        self.calls.append(f"list:{relative}")
        return [e for e in self.values() if "/" not in e.relative_path]

    def values(self):
        return list(self.entries.values())

    def stat(self, relative: str) -> EntryInfo:
        return self.entries[relative]

    def open_for_read(self, relative: str) -> BinaryIO:  # pragma: no cover
        raise NotImplementedError

    def iter_chunks(self, relative: str, offset: int = 0, length: int | None = None,
                    chunk_size: int = 1024 * 1024):
        yield b""

    def fs_stats(self, cap: int) -> FsStats:
        return FsStats(file_count=len(self.entries), folder_count=0)

    def walk(self, cap: int):
        yield from list(self.entries.values())[:cap]

    def save_upload(self, destination_dir, filename, stream, declared_size=None,
                    max_bytes=None, overwrite=False) -> EntryInfo:
        raise NotImplementedError

    def copy(self, source, destination_dir, new_name=None) -> EntryInfo:
        raise NotImplementedError

    def move(self, source, destination_dir, new_name=None) -> EntryInfo:
        raise NotImplementedError

    def rename(self, relative, new_name) -> EntryInfo:
        raise NotImplementedError

    def mkdir(self, relative) -> EntryInfo:
        raise NotImplementedError

    def send_to_trash(self, relative, trash_dir: str) -> str:
        raise NotImplementedError

    def restore_from_trash(self, trash_relative, original_relative) -> EntryInfo:
        raise NotImplementedError

    def purge(self, trash_relative: str) -> None:
        raise NotImplementedError


def _make_device() -> Device:
    return Device(
        volume_identifier="uuid:mock-volume",
        device_name="Mock USB",
        mount_path="/mock/usb",
        filesystem_type="mockfs",
        is_active=True,
    )


def test_runtime_uses_mock_adapter_for_ready_status():
    adapter = MockStorageAdapter()
    rt = VaultRuntime()
    rt.attach(_make_device(), adapter)

    status = rt.status()
    assert status.state == DEVICE_READY
    assert status.identity_matches is True
    assert status.usage is not None
    assert status.usage.free == 600
    assert "probe" in adapter.calls


def test_runtime_detects_mock_disconnection():
    adapter = MockStorageAdapter()
    rt = VaultRuntime()
    rt.attach(_make_device(), adapter)

    adapter.probe_result = False
    status = rt.status()
    assert status.state == "disconnected"

    # require_ready refuses
    import pytest

    from app.core.exceptions import DeviceDisconnected

    with pytest.raises(DeviceDisconnected):
        rt.require_ready()


def test_runtime_detects_mock_identity_mismatch():
    adapter = MockStorageAdapter(volume_id="uuid:another-volume")
    rt = VaultRuntime()
    rt.attach(_make_device(), adapter)

    status = rt.status()
    assert status.state == "identity_mismatch"
    assert status.identity_matches is False


def test_runtime_without_device():
    rt = VaultRuntime()
    status = rt.status()
    assert status.state == "not_registered"
    import pytest

    from app.core.exceptions import DeviceNotRegistered

    with pytest.raises(DeviceNotRegistered):
        _ = rt.adapter
