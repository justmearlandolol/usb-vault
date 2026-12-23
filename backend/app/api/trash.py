"""Recycle bin endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.api import OkResponse, PermanentDeleteRequest, RestoreRequest
from app.services import trash_service

router = APIRouter(prefix="/api/trash", tags=["trash"])


@router.get("", response_model=OkResponse)
def list_trash(db: Session = Depends(get_db)) -> dict:
    items = trash_service.list_trash(db)
    return {"success": True, "data": [i.model_dump() for i in items]}


@router.post("/restore", response_model=OkResponse)
def restore(payload: RestoreRequest, db: Session = Depends(get_db)) -> dict:
    data = trash_service.restore_item(db, payload.path)
    return {"success": True, "data": data}


@router.delete("/permanent", response_model=OkResponse)
def permanent_delete(payload: PermanentDeleteRequest, db: Session = Depends(get_db)) -> dict:
    results = trash_service.purge_items(db, payload.paths, payload.confirm)
    completed = sum(1 for r in results if r["ok"])
    return {
        "success": True,
        "data": {
            "completed": completed,
            "failed": len(results) - completed,
            "results": results,
        },
    }
