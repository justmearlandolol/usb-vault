"""Local filesystem storage adapter.

Cross-platform (Windows 11 / Linux Mint) implementation of
:class:`~app.storage.adapter.StorageAdapter`. All USB access goes through
this class; it never touches paths outside the registered root.

Safe-operation guarantees:

* every path is canonicalized and containment-checked before use;
* copy = write to hidden temp name -> verify (size + checksum) -> atomic rename;
* move verifies the destination before the source disappears (``os.replace``
  is atomic on the same volume; a copy-verify-purge fallback covers the rest);
* delete only ever moves items into the on-USB recycle bin;
* purge (permanent delete) is restricted to recycle-bin internals.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from app.core import security
from app.core.exceptions import (
    ConflictError,
    OperationFailed,
    PathNotFoundError,
    PathValidationError,
    PayloadTooLarge,
)
from app.storage.adapter import StorageAdapter
from app.storage.identity import get_disk_usage, get_volume_identity
from app.storage.types import DiskUsage, EntryInfo, FsStats, VolumeIdentity

_COPY_CHUNK = 1024 * 1024
# Read-back checksum verification for copies up to this size; larger files are
# verified by size + fsync (a speed/strength trade-off for multi-GB files).
_VERIFY_HASH_MAX_BYTES = 1024 * 1024 * 1024
_TMP_PREFIX = ".usb-vault-tmp-"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_COPY_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _entry_info(path: Path, root: Path) -> EntryInfo:
    try:
        st = path.stat()
    except OSError as exc:
        raise PathNotFoundError("The requested item does not exist.") from exc
    is_dir = path.is_dir()
    name = path.name
    extension = None if is_dir else security.extension_of(name)
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError as exc:
        raise PathValidationError("Path escapes the storage root.") from exc
    return EntryInfo(
        name=name,
        relative_path=relative,
        is_dir=is_dir,
        size=0 if is_dir else int(st.st_size),
        modified_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc),
        extension=extension,
        mime_type=None if is_dir else security.guess_mime_type(name),
        previewable=(not is_dir) and security.preview_media_type(name) is not None,
    )


class LocalStorageAdapter(StorageAdapter):
    def __init__(self, root: str | Path, trash_dir_name: str = ".usb-vault-trash"):
        self._raw_root = Path(root)
        self.trash_dir_name = trash_dir_name

    # ------------------------------------------------------------------ #
    # paths
    # ------------------------------------------------------------------ #
    @property
    def root(self) -> Path:
        return Path(os.path.realpath(self._raw_root))

    def _resolve(self, relative: str | None, *, must_exist: bool = False) -> Path:
        rel = security.normalize_relative_path(relative)
        first = rel.split("/", 1)[0] if rel else ""
        if first == self.trash_dir_name or first.startswith(_TMP_PREFIX):
            raise PathValidationError("Recycle bin items are managed by the trash API.")
        return security.resolve_within_root(self.root, rel, must_exist=must_exist)

    def _check_name(self, name: str) -> str:
        """Validate a user-supplied single path segment, including reserved names."""
        name = security.validate_filename(name)
        if name == self.trash_dir_name or name.startswith(_TMP_PREFIX):
            raise PathValidationError("That name is reserved by USB Vault.")
        return name

    @staticmethod
    def _require_file(path: Path) -> None:
        if path.is_dir():
            raise PathValidationError("This operation requires a file, not a folder.")

    @staticmethod
    def _require_dir(path: Path) -> None:
        if not path.is_dir():
            raise PathValidationError("This operation requires a folder.")

    # ------------------------------------------------------------------ #
    # availability / identity / capacity
    # ------------------------------------------------------------------ #
    def probe(self) -> bool:
        try:
            root = self.root
            if not root.is_dir():
                return False
            with os.scandir(root) as entries:
                next(entries, None)  # force a read to catch permission errors
            return True
        except OSError:
            return False

    def volume_identity(self) -> VolumeIdentity:
        return get_volume_identity(self.root)

    def disk_usage(self) -> DiskUsage:
        return get_disk_usage(self.root)

    # ------------------------------------------------------------------ #
    # reading
    # ------------------------------------------------------------------ #
    def list_dir(self, relative: str) -> list[EntryInfo]:
        directory = self._resolve(relative, must_exist=True)
        self._require_dir(directory)
        root = self.root
        items: list[EntryInfo] = []
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    try:
                        link_path = Path(entry.path)
                        rel = link_path.relative_to(root).as_posix()
                    except ValueError:
                        continue
                    if security.is_hidden_or_internal(rel, self.trash_dir_name):
                        continue
                    try:
                        target = Path(os.path.realpath(entry.path))
                        if target != root and root not in target.parents:
                            continue  # symlink escaping the root: never expose
                        if not target.exists():
                            continue  # broken symlink
                        items.append(_entry_info(target, root))
                    except OSError:
                        continue
        except PermissionError as exc:
            raise PathValidationError("Permission denied.") from exc
        except NotADirectoryError as exc:
            raise PathValidationError("Not a folder.") from exc
        return items

    def stat(self, relative: str) -> EntryInfo:
        path = self._resolve(relative, must_exist=True)
        return _entry_info(path, self.root)

    def open_for_read(self, relative: str) -> BinaryIO:
        path = self._resolve(relative, must_exist=True)
        self._require_file(path)
        try:
            return open(path, "rb")
        except OSError as exc:
            raise OperationFailed("Unable to open file.") from exc

    def iter_chunks(
        self,
        relative: str,
        offset: int = 0,
        length: int | None = None,
        chunk_size: int = _COPY_CHUNK,
    ) -> Iterator[bytes]:
        path = self._resolve(relative, must_exist=True)
        self._require_file(path)
        remaining = length
        with open(path, "rb") as handle:
            if offset:
                handle.seek(offset)
            while True:
                if remaining is not None:
                    if remaining <= 0:
                        break
                    chunk = handle.read(min(chunk_size, remaining))
                    remaining -= len(chunk)
                else:
                    chunk = handle.read(chunk_size)
                if not chunk:
                    break
                yield chunk

    def fs_stats(self, cap: int) -> FsStats:
        """Count files/folders from the real filesystem (never from metadata)."""
        root = self.root
        file_count = 0
        folder_count = 0
        truncated = False
        stack: list[Path] = [root]
        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            rel = Path(entry.path).relative_to(root).as_posix()
                        except ValueError:
                            continue
                        if security.is_hidden_or_internal(rel, self.trash_dir_name):
                            continue
                        if file_count + folder_count >= cap:
                            truncated = True
                            stack.clear()
                            break
                        if entry.is_dir(follow_symlinks=False):
                            folder_count += 1
                            stack.append(Path(entry.path))
                        else:
                            file_count += 1
            except OSError:
                continue
        return FsStats(file_count=file_count, folder_count=folder_count, truncated=truncated)

    def walk(self, cap: int) -> Iterator[EntryInfo]:
        root = self.root
        emitted = 0
        stack: list[Path] = [root]
        while stack:
            current = stack.pop()
            try:
                entries = sorted(os.scandir(current), key=lambda e: e.name.lower())
            except OSError:
                continue
            for entry in entries:
                if emitted >= cap:
                    stack.clear()
                    break
                try:
                    link_path = Path(entry.path)
                    rel = link_path.relative_to(root).as_posix()
                except ValueError:
                    continue
                if security.is_hidden_or_internal(rel, self.trash_dir_name):
                    continue
                try:
                    target = Path(os.path.realpath(entry.path))
                    if target != root and root not in target.parents:
                        continue
                    if not target.exists():
                        continue
                    info = _entry_info(target, root)
                except OSError:
                    continue
                emitted += 1
                yield info
                if info.is_dir:
                    stack.append(target)

    # ------------------------------------------------------------------ #
    # writing
    # ------------------------------------------------------------------ #
    def _temp_path(self, parent: Path, suffix: str = "") -> Path:
        return parent / f"{_TMP_PREFIX}{uuid.uuid4().hex}{suffix}"

    @staticmethod
    def _cleanup(path: Path) -> None:
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _fsync_dir(path: Path) -> None:
        """Persist a rename/creation by fsyncing the parent directory."""
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return  # e.g. directories cannot be opened on Windows
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def save_upload(
        self,
        destination_dir: str,
        filename: str,
        stream: BinaryIO,
        declared_size: int | None = None,
        max_bytes: int | None = None,
        overwrite: bool = False,
    ) -> EntryInfo:
        name = self._check_name(filename)
        dest_dir = self._resolve(destination_dir, must_exist=True)
        self._require_dir(dest_dir)

        final = dest_dir / name
        if final.exists() and not overwrite:
            raise ConflictError(f"'{name}' already exists in the destination folder.")

        tmp = self._temp_path(dest_dir, suffix=f".{name}")
        written = 0
        try:
            with open(tmp, "wb") as out:
                while True:
                    chunk = stream.read(_COPY_CHUNK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if max_bytes is not None and written > max_bytes:
                        raise PayloadTooLarge("Upload exceeds the configured size limit.")
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            if declared_size is not None and written != declared_size:
                raise OperationFailed("Upload verification failed: size mismatch.")
            os.replace(tmp, final)
        except BaseException:
            self._cleanup(tmp)
            raise
        self._fsync_dir(dest_dir)
        return _entry_info(final, self.root)

    # ----- copy ---------------------------------------------------------- #
    def copy(self, source: str, destination_dir: str, new_name: str | None = None) -> EntryInfo:
        src = self._resolve(source, must_exist=True)
        dest_dir = self._resolve(destination_dir, must_exist=True)
        self._require_dir(dest_dir)
        name = self._check_name(new_name) if new_name else src.name
        if src == dest_dir / name:
            raise ConflictError("Source and destination are the same.")
        final = dest_dir / name
        if final.exists():
            raise ConflictError(f"'{name}' already exists in the destination folder.")
        if src.is_dir() and (dest_dir == src or dest_dir.is_relative_to(src)):
            raise PathValidationError("Cannot copy a folder into itself.")

        tmp = self._temp_path(dest_dir, suffix=f".{name}")
        try:
            if src.is_dir():
                self._copy_tree(src, tmp)
                self._verify_tree(src, tmp)
            else:
                self._copy_file(src, tmp)
                self._verify_file(src, tmp)
            os.replace(tmp, final)
        except BaseException:
            self._cleanup(tmp)
            raise
        self._fsync_dir(dest_dir)
        return _entry_info(final, self.root)

    def _copy_file(self, src: Path, dst: Path) -> None:
        with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
            shutil.copyfileobj(fsrc, fdst, _COPY_CHUNK)
            fdst.flush()
            os.fsync(fdst.fileno())

    def _copy_tree(self, src: Path, dst: Path) -> None:
        dst.mkdir(parents=True, exist_ok=False)
        for entry in os.scandir(src):
            if entry.is_symlink():
                # Symlinks are never copied: this blocks root escapes and
                # link loops without ever following an untrusted target.
                continue
            s = Path(entry.path)
            d = dst / entry.name
            if entry.is_dir(follow_symlinks=False):
                self._copy_tree(s, d)
            else:
                self._copy_file(s, d)

    def _verify_file(self, src: Path, dst: Path) -> None:
        try:
            src_size = src.stat().st_size
            dst_size = dst.stat().st_size
        except OSError as exc:
            raise OperationFailed("Copy verification failed.") from exc
        if src_size != dst_size:
            raise OperationFailed("Copy verification failed: size mismatch.")
        if src_size <= _VERIFY_HASH_MAX_BYTES:
            if _hash_file(src) != _hash_file(dst):
                raise OperationFailed("Copy verification failed: checksum mismatch.")

    def _walk_summary(self, root_dir: Path) -> tuple[int, int, int]:
        """(files, total bytes, folders) — skipping internal and symlink entries."""
        files = 0
        size = 0
        dirs = 0
        stack = [root_dir]
        while stack:
            current = stack.pop()
            for entry in os.scandir(current):
                if entry.is_symlink():
                    continue  # matches _copy_tree: links are neither copied nor counted
                if entry.is_dir(follow_symlinks=False):
                    dirs += 1
                    stack.append(Path(entry.path))
                else:
                    files += 1
                    try:
                        size += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        return files, size, dirs

    def _verify_tree(self, src: Path, dst: Path) -> None:
        if self._walk_summary(src) != self._walk_summary(dst):
            raise OperationFailed("Copy verification failed: folder contents differ.")

    # ----- move ---------------------------------------------------------- #
    def move(self, source: str, destination_dir: str, new_name: str | None = None) -> EntryInfo:
        src = self._resolve(source, must_exist=True)
        dest_dir = self._resolve(destination_dir, must_exist=True)
        self._require_dir(dest_dir)
        name = self._check_name(new_name) if new_name else src.name
        final = dest_dir / name
        if src == final:
            return _entry_info(src, self.root)
        if final.exists():
            raise ConflictError(f"'{name}' already exists in the destination folder.")
        if src.is_dir() and (dest_dir == src or dest_dir.is_relative_to(src)):
            raise PathValidationError("Cannot move a folder into itself.")

        # Destination has been verified: parent exists, is writable enough for
        # the rename, and there is no name collision.
        try:
            # os.replace is atomic on the same volume: the source only
            # disappears once the destination is in place.
            os.replace(src, final)
        except OSError:
            # Cross-volume fallback: verified copy first, source removed only
            # after the copy exists and passes verification.
            rel_src = security.relative_to_root(self.root, src)
            rel_dest_dir = security.relative_to_root(self.root, dest_dir)
            self.copy(rel_src, rel_dest_dir, new_name=name)
            try:
                if src.is_dir() and not src.is_symlink():
                    shutil.rmtree(src)
                else:
                    src.unlink()
            except OSError as exc:
                raise OperationFailed(
                    "Move incomplete: the copy exists but the original could not be removed."
                ) from exc

        if not final.exists():
            raise OperationFailed("Move failed: destination missing after operation.")
        self._fsync_dir(dest_dir)
        return _entry_info(final, self.root)

    # ----- rename / mkdir ------------------------------------------------ #
    def rename(self, relative: str, new_name: str) -> EntryInfo:
        name = self._check_name(new_name)
        src = self._resolve(relative, must_exist=True)
        if src.name == name:
            return _entry_info(src, self.root)
        dest = src.parent / name
        if dest.exists():
            raise ConflictError(f"'{name}' already exists.")
        try:
            os.replace(src, dest)
        except OSError as exc:
            raise OperationFailed("Rename failed.") from exc
        self._fsync_dir(src.parent)
        return _entry_info(dest, self.root)

    def mkdir(self, relative: str) -> EntryInfo:
        rel = security.normalize_relative_path(relative)
        if not rel:
            raise PathValidationError("Folder name is required.")
        target = self._resolve(rel)
        if target.exists():
            raise ConflictError("An item with that name already exists.")
        parent = target.parent
        if not parent.is_dir():
            raise PathNotFoundError("The parent folder does not exist.")
        try:
            target.mkdir(parents=False)
        except OSError as exc:
            raise OperationFailed("Could not create the folder.") from exc
        self._fsync_dir(parent)
        return _entry_info(target, self.root)

    # ----- recycle bin --------------------------------------------------- #
    def _trash_root(self) -> Path:
        trash = self.root / self.trash_dir_name
        trash.mkdir(mode=0o700, exist_ok=True)
        return trash

    def _resolve_trash_item(self, trash_relative: str) -> Path:
        rel = security.normalize_relative_path(trash_relative)
        first = rel.split("/", 1)[0] if rel else ""
        if first != self.trash_dir_name:
            raise PathValidationError("Not a recycle bin item.")
        return security.resolve_within_root(self.root, rel, must_exist=True)

    def send_to_trash(self, relative: str, trash_dir: str) -> str:
        rel = security.normalize_relative_path(relative)
        if not rel:
            raise PathValidationError("Cannot delete the storage root.")
        first = rel.split("/", 1)[0]
        if first == self.trash_dir_name:
            raise PathValidationError("Recycle bin items cannot be deleted again.")
        if first.startswith(_TMP_PREFIX):
            raise PathValidationError("Temporary files cannot be deleted.")

        src = self._resolve(rel, must_exist=True)
        trash = self._trash_root()
        stamp = _now().strftime("%Y%m%d%H%M%S")
        trash_name = f"{stamp}_{uuid.uuid4().hex[:8]}_{src.name}"
        dest = trash / trash_name
        try:
            os.replace(src, dest)
        except OSError as exc:
            raise OperationFailed("Could not move the item to the recycle bin.") from exc
        self._fsync_dir(trash)
        return f"{self.trash_dir_name}/{trash_name}"

    def restore_from_trash(self, trash_relative: str, original_relative: str) -> EntryInfo:
        src = self._resolve_trash_item(trash_relative)
        rel = security.normalize_relative_path(original_relative)
        if not rel or rel.split("/", 1)[0] == self.trash_dir_name:
            raise PathValidationError("Invalid restore destination.")
        dest = self._resolve(rel)
        if dest.exists():
            raise ConflictError("An item with that name already exists at the original location.")
        if not dest.parent.is_dir():
            raise PathNotFoundError("The original parent folder no longer exists.")
        try:
            os.replace(src, dest)
        except OSError as exc:
            raise OperationFailed("Restore failed.") from exc
        self._fsync_dir(dest.parent)
        return _entry_info(dest, self.root)

    def purge(self, trash_relative: str) -> None:
        """Permanently delete — only callable for recycle-bin internals."""
        target = self._resolve_trash_item(trash_relative)
        try:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            raise OperationFailed("Permanent deletion failed.") from exc
