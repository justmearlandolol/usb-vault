"""Device registration, status, disconnection and identity validation."""
from __future__ import annotations

import shutil

from app.models.entities import Device
from app.storage.types import (
    DEVICE_DISCONNECTED,
    DEVICE_IDENTITY_MISMATCH,
    DEVICE_NOT_REGISTERED,
    DEVICE_READY,
)


def test_status_not_registered_before_registration(client):
    res = client.get("/api/device/status")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["state"] == DEVICE_NOT_REGISTERED
    assert data["registered"] is False


def test_register_validates_path(client, tmp_path):
    res = client.post(
        "/api/device/register",
        json={"mount_path": str(tmp_path / "not-plugged-in")},
    )
    assert res.status_code == 400
    assert res.json()["success"] is False

    res = client.post(
        "/api/device/register", json={"mount_path": "relative/path"}
    )
    assert res.status_code == 400

    # a file (not a folder) is rejected
    f = tmp_path / "file.txt"
    f.write_text("x")
    res = client.post("/api/device/register", json={"mount_path": str(f)})
    assert res.status_code == 400


def test_register_and_status_ready(client, registered):
    res = client.get("/api/device/status")
    data = res.json()["data"]
    assert data["state"] == DEVICE_READY
    assert data["registered"] is True
    assert data["device_name"] == "Test USB"
    assert data["identity_matches"] is True
    assert data["usage"] is not None
    assert data["usage"]["total"] > 0


def test_storage_uses_real_filesystem_stats(client, registered):
    # add a file directly on the "device" (not through the API)
    (registered / "extra.bin").write_bytes(b"x" * 4096)
    res = client.get("/api/device/storage")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["state"] == DEVICE_READY
    assert data["usage"]["total"] > 0
    # hello.txt + docs/notes.txt + media/photo.png + extra.bin
    assert data["file_count"] == 4
    assert data["folder_count"] == 2


def test_disconnection_blocks_operations_and_preserves_metadata(client, registered, usb_root):
    # put something in the trash first so we can prove metadata survives
    res = client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    assert res.status_code == 200

    hidden = registered.with_name(registered.name + "_unplugged")
    shutil.move(str(registered), str(hidden))
    try:
        status = client.get("/api/device/status").json()["data"]
        assert status["state"] == DEVICE_DISCONNECTED

        # filesystem operations are refused — never treated as an empty dir
        assert client.get("/api/files").status_code == 503
        assert client.get("/api/device/storage").status_code == 503
        assert (
            client.get("/api/files/download", params={"path": "docs/notes.txt"}).status_code
            == 503
        )
        res = client.post("/api/files/folder", json={"parent": "", "name": "x"})
        assert res.status_code == 503

        # metadata is preserved while the device is gone
        trash = client.get("/api/trash").json()["data"]
        assert any(t["filename"] == "hello.txt" for t in trash)
    finally:
        shutil.move(str(hidden), str(registered))

    status = client.get("/api/device/status").json()["data"]
    assert status["state"] == DEVICE_READY
    assert client.get("/api/files").status_code == 200


def test_identity_mismatch_detected_and_blocks(client, registered, usb_root):
    # Simulate a different volume appearing at the registered path by
    # corrupting the stored identity (as if a new device were plugged in).
    from app.database.session import SessionLocal

    db = SessionLocal()
    try:
        device = db.query(Device).filter(Device.is_active.is_(True)).first()
        device.volume_identifier = "uuid:some-other-volume"
        db.commit()
    finally:
        db.close()

    # the runtime caches the registration in memory — restart-equivalent check
    # through a fresh runtime reading the same (now different) identity:
    from app.services.runtime import runtime

    device = runtime.device
    assert device is not None
    original = device.volume_identifier
    try:
        device.volume_identifier = "uuid:some-other-volume"
        status = runtime.status()
        assert status.state == DEVICE_IDENTITY_MISMATCH
        assert status.identity_matches is False
        # ops refused with 409
        assert client.get("/api/files").status_code == 409
    finally:
        device.volume_identifier = original
        db = SessionLocal()
        try:
            row = db.query(Device).filter(Device.is_active.is_(True)).first()
            row.volume_identifier = original
            db.commit()
        finally:
            db.close()
    assert client.get("/api/files").status_code == 200


def test_re_register_same_volume_updates_path(client, registered, tmp_path):
    # second root, same underlying volume identity (same filesystem here)
    second = tmp_path / "usb2"
    second.mkdir()
    (second / "only-here.txt").write_text("v2")
    res = client.post(
        "/api/device/register", json={"mount_path": str(second), "device_name": "USB v2"}
    )
    assert res.status_code == 200
    entries = client.get("/api/files").json()["data"]["entries"]
    names = [e["name"] for e in entries]
    assert "only-here.txt" in names
    assert client.get("/api/device/status").json()["data"]["device_name"] == "USB v2"


def test_startup_sync_on_register(client, registered):
    # registration triggers a metadata sync
    from app.database.session import SessionLocal
    from app.models.entities import FileMeta

    db = SessionLocal()
    try:
        rows = db.query(FileMeta).all()
        paths = {r.relative_path for r in rows}
    finally:
        db.close()
    assert "hello.txt" in paths
    assert "docs/notes.txt" in paths
    assert "media/photo.png" in paths
