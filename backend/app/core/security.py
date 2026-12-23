"""Filesystem path security.

Every path that originates from a client is untrusted. This module is the only
place that turns client input into filesystem paths. Guarantees:

* only relative paths are accepted (no absolute paths, no drive letters);
* ``..`` segments, null bytes and control characters are rejected;
* the result is canonicalized (symlinks resolved) and must stay inside the
  registered storage root — symbolic-link escapes are therefore refused;
* filenames are validated for cross-platform safety (Windows reserved names,
  trailing dots/spaces, length limits).

The backend never trusts frontend-provided paths: routers call these helpers
before touching the disk.
"""
from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from app.core.exceptions import PathNotFoundError, PathValidationError

# Windows reserved device names (case-insensitive, with or without extension).
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_MAX_FILENAME_LEN = 255
_CTRL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


# ---------------------------------------------------------------------------
# name / relative-path validation
# ---------------------------------------------------------------------------

def validate_filename(name: str) -> str:
    """Validate a single path segment (file or folder name)."""
    if not isinstance(name, str) or not name.strip():
        raise PathValidationError("Name must not be empty.")
    if name in (".", ".."):
        raise PathValidationError("'.' and '..' are not allowed names.")
    if _CTRL_CHARS.search(name):
        raise PathValidationError("Name contains illegal control characters.")
    if "/" in name or "\\" in name:
        raise PathValidationError("Name must not contain path separators.")
    if len(name.encode("utf-8", errors="ignore")) > _MAX_FILENAME_LEN:
        raise PathValidationError(f"Name exceeds {_MAX_FILENAME_LEN} bytes.")
    if name != name.rstrip(" ."):
        raise PathValidationError("Name must not end with a space or dot (Windows compatibility).")
    stem = name.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED:
        raise PathValidationError(f"'{stem}' is a reserved name on Windows.")
    return name


def normalize_relative_path(raw: str | None) -> str:
    """Normalize a client-supplied relative path to canonical ``/`` form.

    Accepts ``""`` (root), rejects absolute paths, drive letters, ``..``,
    null bytes and empty/whitespace-only segments.
    """
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise PathValidationError("Path must be a string.")
    if _CTRL_CHARS.search(raw):
        raise PathValidationError("Path contains illegal characters.")
    raw = raw.strip()
    if raw in ("", "/", ".", "./"):
        return ""
    # Windows-style absolute paths and drive letters are never accepted.
    if re.match(r"^[a-zA-Z]:", raw) or raw.startswith("\\\\"):
        raise PathValidationError("Absolute paths are not allowed.")
    if raw.startswith("/"):
        raise PathValidationError("Absolute paths are not allowed.")

    parts: list[str] = []
    for seg in raw.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise PathValidationError("Parent directory segments ('..') are not allowed.")
        if len(seg.encode("utf-8", errors="ignore")) > _MAX_FILENAME_LEN:
            raise PathValidationError("Path segment is too long.")
        parts.append(seg)
    if len(parts) > 64:
        raise PathValidationError("Path is too deep.")
    return "/".join(parts)


def join_relative(*segments: str) -> str:
    """Join validated relative segments into a canonical relative path."""
    parts: list[str] = []
    for seg in segments:
        norm = normalize_relative_path(seg)
        if norm:
            parts.append(norm)
    return "/".join(parts)


# ---------------------------------------------------------------------------
# resolution against the storage root
# ---------------------------------------------------------------------------

def resolve_within_root(
    root: str | Path,
    relative: str | None,
    *,
    must_exist: bool = False,
    allow_missing_leaf: bool = True,
) -> Path:
    """Resolve ``relative`` inside ``root`` and prove it stays inside.

    Returns an absolute, symlink-free path guaranteed to be within ``root``.
    Raises :class:`PathValidationError` (traversal / escape) or
    :class:`PathNotFoundError` when ``must_exist`` and the target is missing.
    """
    if not root:
        raise PathValidationError("Storage root is not configured.")

    root_path = Path(root)
    try:
        root_real = root_path.resolve(strict=True)
    except OSError as exc:  # root missing, unreadable, or device unplugged
        raise PathNotFoundError("Storage root is unavailable.") from exc
    if not root_real.is_dir():
        raise PathNotFoundError("Storage root is unavailable.")

    rel = normalize_relative_path(relative)
    parts = rel.split("/") if rel else []
    target_abs = root_real.joinpath(*parts) if parts else root_real

    # ``realpath`` resolves every symlink component — including broken ones and
    # those pointing outside the root — so a containment check on the result
    # defeats symbolic-link escapes even when the final component is missing.
    target_real = Path(os.path.realpath(target_abs))

    if target_real != root_real and root_real not in target_real.parents:
        raise PathValidationError("Path escapes the storage root.")

    if must_exist and not target_real.exists():
        raise PathNotFoundError("The requested item does not exist.")

    if not allow_missing_leaf and not target_real.exists():
        raise PathNotFoundError("The requested item does not exist.")

    return target_real


def relative_to_root(root: str | Path, absolute: Path) -> str:
    """Convert an absolute path back to a root-relative, ``/``-separated path."""
    root_real = Path(root).resolve(strict=True)
    try:
        rel = absolute.resolve(strict=True).relative_to(root_real)
    except ValueError as exc:
        raise PathValidationError("Path escapes the storage root.") from exc
    return rel.as_posix()


def is_within_root(root: str | Path, absolute: Path) -> bool:
    try:
        root_real = Path(root).resolve(strict=True)
        target = absolute.resolve(strict=False)
    except OSError:
        return False
    return target == root_real or root_real in target.parents


def is_hidden_or_internal(relative: str, trash_dir_name: str) -> bool:
    """Hide recycle-bin internals and temporary operation files from listings.

    Other dotfiles (``.bashrc`` etc.) remain visible — they are legitimate
    content of the device.
    """
    first = relative.split("/", 1)[0]
    return first == trash_dir_name or first.startswith(".usb-vault-")


# ---------------------------------------------------------------------------
# preview safety
# ---------------------------------------------------------------------------

PREVIEW_IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp"}
PREVIEW_VIDEO_EXTS = {"mp4", "webm"}
PREVIEW_TEXT_EXTS = {"txt", "json", "csv"}
PREVIEW_PDF_EXTS = {"pdf"}
PREVIEW_EXTS = (
    PREVIEW_IMAGE_EXTS | PREVIEW_VIDEO_EXTS | PREVIEW_TEXT_EXTS | PREVIEW_PDF_EXTS
)

# Extension -> media type. Text types are deliberately served as plain text /
# JSON so an uploaded .html/.svg can never execute in the browser.
EXTENSION_MEDIA_TYPES: dict[str, str] = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "pdf": "application/pdf",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "csv": "text/plain; charset=utf-8",
}


def extension_of(filename: str) -> str:
    return PurePosixPath(filename).suffix.lower().lstrip(".")


def preview_media_type(filename: str) -> str | None:
    ext = extension_of(filename)
    if ext in PREVIEW_EXTS:
        return EXTENSION_MEDIA_TYPES.get(ext)
    return None


def guess_mime_type(filename: str) -> str:
    import mimetypes

    ext = extension_of(filename)
    if ext in EXTENSION_MEDIA_TYPES:
        return EXTENSION_MEDIA_TYPES[ext]
    mime, _ = mimetypes.guess_type(filename)
    return mime or "application/octet-stream"


__all__ = [
    "validate_filename",
    "normalize_relative_path",
    "join_relative",
    "resolve_within_root",
    "relative_to_root",
    "is_within_root",
    "is_hidden_or_internal",
    "preview_media_type",
    "extension_of",
    "guess_mime_type",
    "PREVIEW_EXTS",
    "PREVIEW_IMAGE_EXTS",
    "PREVIEW_VIDEO_EXTS",
    "PREVIEW_TEXT_EXTS",
    "PREVIEW_PDF_EXTS",
    "EXTENSION_MEDIA_TYPES",
]
