"""USB Vault — FastAPI application.

Binds to 127.0.0.1 only (see scripts and README). The frontend is served
from the same origin; no CORS is enabled because nothing else may call the API.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import device, files, health, trash
from app.core.config import settings
from app.core.exceptions import VaultError
from app.database.session import SessionLocal, init_db
from app.services import device_service, sync_service
from app.services.runtime import runtime
from app.storage.types import DEVICE_READY

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. initialize the database connection / schema
    init_db()
    db = SessionLocal()
    try:
        # 2-4. load the registered device and verify it
        device_service.load_active_device(db)
        status = runtime.status()
        logger.info("device state on startup: %s", status.state)
        # 5. load/synchronize metadata when the device is verified online
        if status.state == DEVICE_READY:
            try:
                result = sync_service.sync_metadata(db)
                logger.info(
                    "startup sync: indexed=%s removed=%s (%s ms)",
                    result["indexed"],
                    result["removed"],
                    result["duration_ms"],
                )
            except Exception:  # noqa: BLE001 - startup must not crash on sync errors
                logger.warning("startup metadata sync failed", exc_info=True)
    finally:
        db.close()
    # 6. the server is started by uvicorn (see scripts/run_dev.sh)
    yield


app = FastAPI(
    title="USB Vault",
    description="Local-only USB file management system.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url=None,
)

app.include_router(health.router)
app.include_router(device.router)
app.include_router(files.router)
app.include_router(trash.router)

if FRONTEND_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


# --------------------------------------------------------------------------- #
# error handling — consistent envelopes, no internal details leaked
# --------------------------------------------------------------------------- #
@app.exception_handler(VaultError)
async def vault_error_handler(request: Request, exc: VaultError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": {"code": exc.code, "message": exc.message}},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", ()) if x != "body")
        msg = err.get("msg", "invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    message = "; ".join(parts)[:500] or "Request validation failed."
    return JSONResponse(
        status_code=400,
        content={"success": False, "error": {"code": "validation_error", "message": message}},
    )


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": {"code": "http_error", "message": str(exc.detail)},
        },
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": {"code": "internal_error", "message": "Internal server error."},
        },
    )


# --------------------------------------------------------------------------- #
# optional DNS-rebinding guard (server already binds to loopback only)
# --------------------------------------------------------------------------- #
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


@app.middleware("http")
async def host_guard(request: Request, call_next):
    if settings.strict_host_check:
        host = request.headers.get("host", "")
        hostname = host.rsplit(":", 1)[0].strip("[]")
        if hostname and hostname not in _LOOPBACK_HOSTS:
            return JSONResponse(
                status_code=403,
                content={
                    "success": False,
                    "error": {"code": "forbidden", "message": "Access denied."},
                },
            )
    return await call_next(request)


# --------------------------------------------------------------------------- #
# frontend
# --------------------------------------------------------------------------- #
@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "assets" / "icons" / "favicon.svg",
                        media_type="image/svg+xml")
