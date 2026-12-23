"""Streaming file responses with HTTP Range support.

Large media files are never loaded into memory: responses stream from disk
in chunks. ``Range`` enables seeking in video previews without downloading
the whole file.
"""
from __future__ import annotations

import re
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from app.storage.adapter import StorageAdapter

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _quote_filename(name: str) -> str:
    try:
        ascii_name = name.encode("ascii", "ignore").decode("ascii")
    except Exception:  # noqa: BLE001
        ascii_name = ""
    fallback = ascii_name.replace('"', "") or "download"
    return f"filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def _etag(info) -> str:
    mtime = int(info.modified_at.timestamp()) if info.modified_at else 0
    return f'W/"{info.size:x}-{mtime:x}"'


def build_file_response(
    request: Request,
    adapter: StorageAdapter,
    relative: str,
    *,
    as_download: bool,
    media_type: str | None = None,
) -> Response:
    """Stream a file with Range, ETag and hardened headers."""
    info = adapter.stat(relative)
    if info.is_dir:
        from app.core.exceptions import PathValidationError

        raise PathValidationError("Folders cannot be downloaded.")

    size = info.size
    filename = info.name
    content_type = media_type or info.mime_type or "application/octet-stream"

    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": (
            f"{'attachment' if as_download else 'inline'}; {_quote_filename(filename)}"
        ),
        "X-Content-Type-Options": "nosniff",
        "ETag": _etag(info),
        "Cache-Control": "private, max-age=0, must-revalidate",
    }

    # Conditional request -> 304 (preview images/videos hit this often).
    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match == base_headers["ETag"]:
        return Response(status_code=304, headers=base_headers)

    start, end = 0, max(size - 1, 0)
    status_code = 200

    range_header = request.headers.get("range")
    if range_header:
        match = _RANGE_RE.match(range_header.strip())
        if not match:
            return Response(
                status_code=416,
                headers={**base_headers, "Content-Range": f"bytes */{size}"},
            )
        raw_start, raw_end = match.group(1), match.group(2)
        if not raw_start and not raw_end:
            return Response(
                status_code=416,
                headers={**base_headers, "Content-Range": f"bytes */{size}"},
            )
        if not raw_start:
            # suffix range: last N bytes
            suffix = int(raw_end)
            start = max(size - suffix, 0) if size else 0
            end = max(size - 1, 0)
        else:
            start = int(raw_start)
            end = int(raw_end) if raw_end else max(size - 1, 0)
        if size == 0 or start >= size or start > end:
            return Response(
                status_code=416,
                headers={**base_headers, "Content-Range": f"bytes */{size}"},
            )
        end = min(end, size - 1)
        status_code = 206

    length = (end - start + 1) if size else 0
    headers = {**base_headers, "Content-Length": str(length)}
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    def _stream():
        if length:
            yield from adapter.iter_chunks(relative, offset=start, length=length)

    return StreamingResponse(
        _stream(),
        status_code=status_code,
        media_type=content_type,
        headers=headers,
    )
