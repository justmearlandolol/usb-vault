"""Abstract storage adapter.

The backend is the only component allowed to interact with the USB
filesystem; it does so exclusively through an adapter implementing this
interface. Tests substitute a mock/temp-directory adapter.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from app.storage.types import DiskUsage, EntryInfo, FsStats, VolumeIdentity


class StorageAdapter(ABC):
    """Raw filesystem mechanics for the registered storage root."""

    @property
    @abstractmethod
    def root(self) -> Path:
        """Absolute, resolved storage root."""

    # --- availability -----------------------------------------------------
    @abstractmethod
    def probe(self) -> bool:
        """True when the storage root is currently accessible."""

    @abstractmethod
    def volume_identity(self) -> VolumeIdentity:
        ...

    @abstractmethod
    def disk_usage(self) -> DiskUsage:
        ...

    # --- reading ----------------------------------------------------------
    @abstractmethod
    def list_dir(self, relative: str) -> list[EntryInfo]:
        ...

    @abstractmethod
    def stat(self, relative: str) -> EntryInfo:
        ...

    @abstractmethod
    def open_for_read(self, relative: str) -> BinaryIO:
        ...

    @abstractmethod
    def iter_chunks(self, relative: str, offset: int = 0, length: int | None = None,
                    chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
        ...

    @abstractmethod
    def fs_stats(self, cap: int) -> FsStats:
        """Walk the real filesystem and count files/folders."""

    @abstractmethod
    def walk(self, cap: int) -> Iterator[EntryInfo]:
        """Yield every visible entry on the device (internal items excluded)."""

    # --- writing ----------------------------------------------------------
    @abstractmethod
    def save_upload(self, destination_dir: str, filename: str, stream: BinaryIO,
                    declared_size: int | None = None, max_bytes: int | None = None,
                    overwrite: bool = False) -> EntryInfo:
        ...

    @abstractmethod
    def copy(self, source: str, destination_dir: str, new_name: str | None = None) -> EntryInfo:
        """Verified copy: temp destination -> verify -> atomic rename."""
        ...

    @abstractmethod
    def move(self, source: str, destination_dir: str, new_name: str | None = None) -> EntryInfo:
        """Move; source is only removed after the destination is verified."""
        ...

    @abstractmethod
    def rename(self, relative: str, new_name: str) -> EntryInfo:
        ...

    @abstractmethod
    def mkdir(self, relative: str) -> EntryInfo:
        ...

    @abstractmethod
    def send_to_trash(self, relative: str, trash_dir: str) -> str:
        """Move an item into the on-USB recycle bin; returns trash-relative path."""
        ...

    @abstractmethod
    def restore_from_trash(self, trash_relative: str, original_relative: str) -> EntryInfo:
        ...

    @abstractmethod
    def purge(self, trash_relative: str) -> None:
        """Permanently destroy an item (explicit user confirmation required)."""
