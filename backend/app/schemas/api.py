"""Request/response schemas for the REST API.

Requests are strictly validated; responses use a consistent envelope:
``{"success": true, "data": ...}`` or ``{"success": false, "error": {...}}``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


# --------------------------------------------------------------------------- #
# envelope
# --------------------------------------------------------------------------- #
class ErrorBody(BaseModel):
    code: str
    message: str


class OkResponse(BaseModel):
    success: bool = True
    data: Any = None


class ErrorResponse(BaseModel):
    success: bool = False
    error: ErrorBody


# --------------------------------------------------------------------------- #
# requests
# --------------------------------------------------------------------------- #
class RegisterDeviceRequest(BaseModel):
    mount_path: str = Field(min_length=1, max_length=4096)
    device_name: str | None = Field(default=None, max_length=255)

    @field_validator("mount_path")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("mount_path is required")
        return value


class CopyMoveRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=500)
    destination: str = ""  # "" = storage root


class RenameRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    new_name: str = Field(min_length=1, max_length=255)


class FolderRequest(BaseModel):
    parent: str = ""  # relative parent folder, "" = root
    name: str = Field(min_length=1, max_length=255)


class DeleteRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=500)


class WriteModeRequest(BaseModel):
    """Global write-access toggle. ``enabled=false`` engages read-only mode."""

    enabled: bool


class RestoreRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096,
                      description="Recycle-bin-relative path of the item")


class PermanentDeleteRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=500)
    confirm: bool = False


# --------------------------------------------------------------------------- #
# responses
# --------------------------------------------------------------------------- #
class EntryOut(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: int
    modified_at: datetime | None = None
    extension: str | None = None
    mime_type: str | None = None
    previewable: bool = False


class FileListData(BaseModel):
    path: str
    parent: str | None
    breadcrumbs: list[dict[str, str]]
    entries: list[EntryOut]
    sort_by: str = "name"
    order: str = "asc"
    total: int = 0


class DiskUsageOut(BaseModel):
    total: int
    used: int
    free: int
    percent_used: float


class DeviceStatusOut(BaseModel):
    state: str
    message: str
    registered: bool
    device_name: str | None = None
    mount_path: str | None = None
    volume_identifier: str | None = None
    filesystem_type: str | None = None
    identity_matches: bool | None = None
    usage: DiskUsageOut | None = None
    last_seen_at: datetime | None = None
    write_enabled: bool | None = None
    read_only: bool = True


class StorageData(BaseModel):
    device_name: str
    mount_path: str
    filesystem_type: str | None = None
    usage: DiskUsageOut
    file_count: int
    folder_count: int
    counts_truncated: bool = False
    state: str = "ready"


class OperationResult(BaseModel):
    path: str
    ok: bool
    error: str | None = None


class OperationBatchData(BaseModel):
    completed: int
    failed: int
    results: list[OperationResult]


class TrashItemOut(BaseModel):
    id: int
    original_path: str
    trash_path: str
    filename: str
    file_size: int
    is_dir: bool
    deleted_at: datetime


class SyncData(BaseModel):
    indexed: int
    removed: int
    device_id: int
    duration_ms: int


class HealthData(BaseModel):
    status: Literal["ok"] = "ok"
    database: str
    device_state: str


class SearchData(BaseModel):
    query: str
    results: list[EntryOut]
    truncated: bool = False
