"""File manager endpoints."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.responses import build_file_response
from app.core import security
from app.core.exceptions import PathValidationError, UnsupportedMediaType
from app.database.session import get_db
from app.schemas.api import (
    CopyMoveRequest,
    DeleteRequest,
    FolderRequest,
    OkResponse,
    RenameRequest,
)
from app.services import file_service
from app.services.runtime import runtime

router = APIRouter(prefix="/api/files", tags=["files"])
logger = logging.getLogger(__name__)


# ----- read --------------------------------------------------------------- #
@router.get("", response_model=OkResponse)
def list_files(
    path: str = Query(default=""),
    sort_by: str = Query(default="name"),
    order: str = Query(default="asc"),
    category: str | None = Query(default=None),
) -> dict:
    data = file_service.list_files(
        path=path, sort_by=sort_by, order=order, category=category
    )
    return {"success": True, "data": data}


@router.get("/overview", response_model=OkResponse)
def overview() -> dict:
    return {"success": True, "data": file_service.overview()}


@router.get("/search", response_model=OkResponse)
def search(q: str = Query(default="", max_length=256)) -> dict:
    return {"success": True, "data": file_service.search_files(q)}


@router.get("/metadata")
def metadata(path: str = Query(default="", max_length=4096)) -> dict:
    data = file_service.get_metadata(path)
    return {"success": True, "data": data}


@router.get("/download")
def download(request: Request, path: str = Query(..., max_length=4096)):
    _, adapter = runtime.require_ready()
    rel = security.normalize_relative_path(path)
    return build_file_response(request, adapter, rel, as_download=True)


@router.get("/preview")
def preview(request: Request, path: str = Query(..., max_length=4096)):
    _, adapter = runtime.require_ready()
    rel = security.normalize_relative_path(path)
    filename = rel.rsplit("/", 1)[-1]
    media_type = security.preview_media_type(filename)
    if media_type is None:
        # Never render an untrusted/unknown type in the preview pane.
        raise UnsupportedMediaType("This file type cannot be previewed.")
    return build_file_response(
        request, adapter, rel, as_download=False, media_type=media_type
    )


# ----- write -------------------------------------------------------------- #
@router.post("/upload", response_model=OkResponse)
async def upload(
    destination: str = Form(default=""),
    overwrite: bool = Form(default=False),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> dict:
    if not files:
        raise PathValidationError("No files were provided.")
    payloads = [
        (f.filename or "", f.file, f.size) for f in files  # streamed from disk buffer
    ]
    saved = file_service.upload_files(
        db, destination, payloads, overwrite=bool(overwrite)
    )
    return {
        "success": True,
        "data": {"uploaded": len(saved), "entries": [e.model_dump() for e in saved]},
    }


@router.post("/copy", response_model=OkResponse)
def copy(payload: CopyMoveRequest, db: Session = Depends(get_db)) -> dict:
    results = file_service.copy_items(db, payload.paths, payload.destination)
    return _batch_response(results)


@router.post("/move", response_model=OkResponse)
def move(payload: CopyMoveRequest, db: Session = Depends(get_db)) -> dict:
    results = file_service.move_items(db, payload.paths, payload.destination)
    return _batch_response(results)


@router.post("/rename", response_model=OkResponse)
def rename(payload: RenameRequest, db: Session = Depends(get_db)) -> dict:
    entry = file_service.rename_item(db, payload.path, payload.new_name)
    return {"success": True, "data": entry.model_dump()}


@router.post("/folder", response_model=OkResponse)
def create_folder(payload: FolderRequest, db: Session = Depends(get_db)) -> dict:
    entry = file_service.create_folder(db, payload.parent, payload.name)
    return {"success": True, "data": entry.model_dump()}


@router.delete("", response_model=OkResponse)
def delete(payload: DeleteRequest, db: Session = Depends(get_db)) -> dict:
    """Move items to the recycle bin (never permanent)."""
    results = file_service.delete_items(db, payload.paths)
    return _batch_response(results)


def _batch_response(results) -> dict:
    completed = sum(1 for r in results if r.ok)
    failed = len(results) - completed
    return {
        "success": True,
        "data": {
            "completed": completed,
            "failed": failed,
            "results": [r.model_dump() for r in results],
        },
    }
