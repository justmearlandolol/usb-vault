"""Liveness/health endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.services.runtime import runtime
from app.storage.types import DEVICE_NOT_REGISTERED

router = APIRouter(tags=["system"])


@router.get("/api/health")
def health(db: Session = Depends(get_db)) -> dict:
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
    except Exception:  # noqa: BLE001
        database = "error"
    status = runtime.status()
    payload = {
        "status": "ok" if database == "ok" else "degraded",
        "database": database,
        "device_state": status.state or DEVICE_NOT_REGISTERED,
    }
    return {"success": True, "data": payload}
