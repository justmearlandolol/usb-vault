"""Device endpoints: status, storage statistics, registration, sync."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.exceptions import VaultError
from app.database.session import get_db
from app.schemas.api import (
    OkResponse,
    RegisterDeviceRequest,
    WriteModeRequest,
)
from app.services import device_service, sync_service

router = APIRouter(prefix="/api/device", tags=["device"])
logger = logging.getLogger(__name__)


@router.get("/status", response_model=OkResponse)
def device_status(db: Session = Depends(get_db)) -> dict:
    try:
        status = device_service.get_status(db)
    except VaultError:
        raise
    except Exception:
        # A backend failure must NEVER be reported as a physical USB
        # disconnection: real disconnects come from the status state machine
        # (usb_disconnected), unexpected faults become backend_error/500 and
        # the frontend renders them as "Server error", not "Disconnected".
        logger.exception("device status computation failed")
        raise VaultError(
            "Device status could not be determined due to an internal error.",
            code="backend_error",
            status_code=500,
        ) from None
    data = {
        "state": status.state,
        "message": status.message,
        "registered": status.registered,
        "device_name": status.device_name,
        "mount_path": status.mount_path,
        "volume_identifier": status.volume_identifier,
        "filesystem_type": status.filesystem_type,
        "identity_matches": status.identity_matches,
        "usage": (
            {
                "total": status.usage.total,
                "used": status.usage.used,
                "free": status.usage.free,
                "percent_used": status.usage.percent_used,
            }
            if status.usage
            else None
        ),
        "last_seen_at": status.last_seen_at,
        "write_enabled": status.write_enabled,
        "read_only": (status.write_enabled is False),
    }
    return {"success": True, "data": data}


@router.post("/write-mode", response_model=OkResponse)
def set_write_mode(payload: WriteModeRequest, db: Session = Depends(get_db)) -> dict:
    """Global read-only toggle: explicitly activate or revoke USB write access."""
    data = device_service.set_write_mode(db, payload.enabled)
    return {"success": True, "data": data}


@router.get("/storage", response_model=OkResponse)
def device_storage(db: Session = Depends(get_db)) -> dict:
    # Raises 503 (usb_disconnected / not_registered) when unavailable.
    return {"success": True, "data": device_service.get_storage(db)}


@router.post("/register", response_model=OkResponse)
def register(payload: RegisterDeviceRequest, db: Session = Depends(get_db)) -> dict:
    device = device_service.register_device(db, payload.mount_path, payload.device_name)
    # Metadata is synchronized as part of the startup/registration flow.
    data: dict = {
        "device": {
            "id": device.id,
            "device_name": device.device_name,
            "mount_path": device.mount_path,
            "volume_identifier": device.volume_identifier,
            "filesystem_type": device.filesystem_type,
            "total_capacity": device.total_capacity,
            "registered_at": device.registered_at,
            "last_seen_at": device.last_seen_at,
        }
    }
    try:
        data["sync"] = sync_service.sync_metadata(db)
    except VaultError as exc:
        data["sync"] = {"skipped": True, "reason": exc.message}
    status = device_service.get_status(db)
    data["status"] = {
        "state": status.state,
        "message": status.message,
        "identity_matches": status.identity_matches,
    }
    return {"success": True, "data": data}


@router.post("/sync", response_model=OkResponse)
def sync(db: Session = Depends(get_db)) -> dict:
    result = sync_service.sync_metadata(db)
    return {"success": True, "data": result}
