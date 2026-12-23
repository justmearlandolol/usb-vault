"""Cross-platform volume identification and capacity probing.

All OS-specific logic lives here (and in :mod:`app.storage.local`), so the
rest of the application never assumes Windows drive letters or Unix mount
points.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

from app.storage.types import DiskUsage, VolumeIdentity

_IS_WINDOWS = platform.system() == "Windows"


def _run(cmd: list[str], timeout: float = 5.0) -> str | None:
    """Run a small helper command; returns stripped stdout or None.

    Never raises — identification must degrade gracefully.
    """
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _identity_linux(root: Path) -> VolumeIdentity:
    st = os.stat(root)
    uuid: str | None = None

    # Preferred: match the mount point's device number against /dev/disk/by-uuid.
    by_uuid = Path("/dev/disk/by-uuid")
    if by_uuid.is_dir():
        try:
            for link in by_uuid.iterdir():
                try:
                    if os.stat(link).st_rdev == st.st_dev:
                        uuid = link.name
                        break
                except (OSError, AttributeError):
                    continue
        except OSError:
            pass

    # Fallback: util-linux findmnt.
    if not uuid:
        uuid = _run(["findmnt", "-n", "-o", "UUID", "--target", str(root)])

    fs_type = _run(["findmnt", "-n", "-o", "FSTYPE", "--target", str(root)])

    if uuid:
        identifier = f"uuid:{uuid}"
    else:
        # Last resort: the kernel device number. Stable while the device stays
        # mounted; combined with fs type it is good enough for detection.
        identifier = f"dev:{st.st_dev}"

    return VolumeIdentity(
        volume_identifier=identifier,
        filesystem_type=fs_type,
        device_number=st.st_dev,
    )


def _identity_windows(root: Path) -> VolumeIdentity:
    drive = os.path.splitdrive(str(root.resolve()))[0]
    serial: str | None = None
    fs_name: str | None = None
    if drive:
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            serial_buf = ctypes.c_uint32(0)
            fs_buf = ctypes.create_unicode_buffer(32)
            ok = kernel32.GetVolumeInformationW(
                ctypes.c_wchar_p(drive + "\\"),
                None,
                0,
                ctypes.byref(serial_buf),
                None,
                None,
                fs_buf,
                32,
            )
            if ok:
                serial = f"{serial_buf.value:08X}"
                fs_name = fs_name or fs_buf.value
        except Exception:  # noqa: BLE001 - identification must never crash
            serial = None

    identifier = f"serial:{serial}" if serial else f"drive:{drive.upper() or str(root)}"
    return VolumeIdentity(
        volume_identifier=identifier,
        filesystem_type=fs_name,
        device_number=None,
    )


def get_volume_identity(root: str | Path) -> VolumeIdentity:
    """Return a stable identity for the volume that holds ``root``."""
    path = Path(root)
    try:
        if _IS_WINDOWS:
            return _identity_windows(path)
        return _identity_linux(path)
    except OSError:
        return VolumeIdentity(volume_identifier="unknown", filesystem_type=None)


def get_filesystem_type(root: str | Path) -> str | None:
    return get_volume_identity(root).filesystem_type


def get_disk_usage(root: str | Path) -> DiskUsage:
    """Real filesystem statistics (never estimated from metadata)."""
    usage = shutil.disk_usage(root)
    return DiskUsage(total=usage.total, used=usage.used, free=usage.free)
