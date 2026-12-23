"""Test bootstrap.

* starts a throwaway bundled PostgreSQL server (pgserver) and a fresh
  ``usbvault_test`` database — never the developer's real database;
* points the app's DATABASE_URL at it *before* any app import;
* provides a FastAPI TestClient whose lifespan mirrors production startup;
* re-registers a temporary directory as the "USB device" for every test.

No test ever touches a real USB device: all storage lives in pytest
temporary directories.
"""
from __future__ import annotations

import atexit
import os
import sys
import tempfile
from pathlib import Path

import pytest

# --------------------------------------------------------------------------- #
# environment — must happen before importing the application
# --------------------------------------------------------------------------- #
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
sys.path.insert(0, str(BACKEND))

import pgserver  # noqa: E402
import psycopg  # noqa: E402

_PGDATA = Path(tempfile.mkdtemp(prefix="usbvault_test_pg_"))
_server = pgserver.get_server(_PGDATA, cleanup_mode="stop")
atexit.register(lambda: _server.cleanup())

_uri = _server.get_uri()
_base, _, _query = _uri.partition("?")
with psycopg.connect(_uri, autocommit=True) as _conn:
    _conn.execute("DROP DATABASE IF EXISTS usbvault_test")
    _conn.execute("CREATE DATABASE usbvault_test")

_test_url = f"{_base.rsplit('/', 1)[0]}/usbvault_test"
if _query:
    _test_url = f"{_test_url}?{_query}"
os.environ["DATABASE_URL"] = _test_url

from fastapi.testclient import TestClient  # noqa: E402


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def app():
    from app.main import app as fastapi_app

    return fastapi_app


@pytest.fixture(scope="session")
def client(app):
    """TestClient with the production lifespan (init_db + startup hooks)."""
    with TestClient(app) as test_client:
        yield test_client


def _truncate_all() -> None:
    from app.database.base import Base
    from app.database.session import SessionLocal
    from app.services.runtime import runtime

    db = SessionLocal()
    try:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.commit()
    finally:
        db.close()
    # the runtime holds the in-memory device registration — reset it too
    runtime.detach()


@pytest.fixture(autouse=True)
def clean_db():
    """Full metadata isolation between tests."""
    _truncate_all()
    yield
    _truncate_all()


@pytest.fixture
def usb_root(tmp_path) -> Path:
    """A temporary directory standing in for the mounted USB device."""
    root = tmp_path / "usb"
    (root / "docs").mkdir(parents=True)
    (root / "media").mkdir()
    (root / "hello.txt").write_text("hello vault", encoding="utf-8")
    (root / "docs" / "notes.txt").write_text("some notes", encoding="utf-8")
    (root / "media" / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    return root


@pytest.fixture
def registered(client, usb_root):
    """The temporary USB root registered as the active device WITH explicit
    write activation (as a user would do in Settings).

    Tests that cover the default read-only state use the ``ro_device``
    fixture instead.
    """
    res = client.post(
        "/api/device/register",
        json={"mount_path": str(usb_root), "device_name": "Test USB"},
    )
    assert res.status_code == 200, res.text
    # explicit activation — never implicit
    res = client.post("/api/device/write-mode", json={"enabled": True})
    assert res.status_code == 200, res.text
    assert res.json()["data"]["write_enabled"] is True
    return usb_root


@pytest.fixture
def ro_device(client, usb_root):
    """A freshly registered device left in its DEFAULT read-only state."""
    res = client.post(
        "/api/device/register",
        json={"mount_path": str(usb_root), "device_name": "RO USB"},
    )
    assert res.status_code == 200, res.text
    status = client.get("/api/device/status").json()["data"]
    assert status["write_enabled"] is False, "new device must default to read-only"
    return usb_root


@pytest.fixture
def runtime_device(usb_root):
    """A standalone VaultRuntime bound to the temp root (unit tests only)."""
    from app.models.entities import Device
    from app.services.runtime import VaultRuntime
    from app.storage.local import LocalStorageAdapter

    device = Device(
        volume_identifier="uuid:test-volume",
        device_name="Unit USB",
        mount_path=str(usb_root),
        filesystem_type="testfs",
        is_active=True,
    )
    adapter = LocalStorageAdapter(usb_root, trash_dir_name=".usb-vault-trash")
    rt = VaultRuntime()
    rt.attach(device, adapter)
    return rt
