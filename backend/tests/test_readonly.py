"""Data-protection hardening: read-only safety mode.

Covers the post-completion requirements:
* new devices start in read-only mode;
* registration and metadata scanning never modify the device;
* every filesystem mutation is blocked by the BACKEND until explicit
  activation; the global toggle can be flipped both ways;
* destructive actions keep their confirmation gate;
* existing files are never overwritten silently;
* disconnection protection keeps precedence; metadata is preserved.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root: Path) -> dict:
    """Full content+metadata fingerprint of the device tree.

    Any write performed by the backend (even a rewritten file with equal
    content) changes an mtime and fails the comparison.
    """
    snap: dict = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        st = p.lstat()
        if p.is_symlink():
            snap[rel] = ("link", str(p.readlink()), st.st_mtime_ns)
        elif p.is_dir():
            snap[rel] = ("dir", st.st_mtime_ns)
        else:
            snap[rel] = ("file", st.st_size, st.st_mtime_ns, _sha(p))
    return snap


def _db_counts() -> tuple[int, int]:
    from app.database.session import SessionLocal
    from app.models.entities import FileMeta, TrashItem

    db = SessionLocal()
    try:
        return (
            db.query(FileMeta).count(),
            db.query(TrashItem).count(),
        )
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# 1. default read-only state
# --------------------------------------------------------------------------- #
def test_new_device_starts_read_only(client, usb_root):
    res = client.post(
        "/api/device/register", json={"mount_path": str(usb_root), "device_name": "Fresh"}
    )
    assert res.status_code == 200
    assert res.json()["data"]["status"]["state"] == "ready"

    status = client.get("/api/device/status").json()["data"]
    assert status["write_enabled"] is False
    assert status["read_only"] is True
    assert status["state"] == "ready"  # online, but writes off


def test_write_mode_requires_a_registered_device(client):
    res = client.post("/api/device/write-mode", json={"enabled": True})
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "device_not_registered"


def test_write_mode_validates_payload(client, ro_device):
    res = client.post("/api/device/write-mode", json={})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "validation_error"


# --------------------------------------------------------------------------- #
# 2 & 3. registration / scanning never modify the device
# --------------------------------------------------------------------------- #
def test_registration_and_sync_never_modify_device(client, usb_root):
    before = snapshot(usb_root)

    res = client.post(
        "/api/device/register", json={"mount_path": str(usb_root), "device_name": "RO"}
    )
    assert res.status_code == 200
    assert res.json()["data"]["sync"]["indexed"] >= 4

    res = client.post("/api/device/sync")
    assert res.status_code == 200

    assert snapshot(usb_root) == before, "registration/sync modified the device"


def test_sync_is_read_only_even_with_writes_enabled(client, registered):
    before = snapshot(registered)
    client.post("/api/device/sync")
    client.post("/api/device/sync")
    assert snapshot(registered) == before


# --------------------------------------------------------------------------- #
# 4. write operations blocked in read-only mode (backend-enforced)
# --------------------------------------------------------------------------- #
def _call_upload(client):
    return client.post(
        "/api/files/upload",
        data={"destination": ""},
        files=[("files", ("evil.txt", b"x", "text/plain"))],
    )


def _call_copy(client):
    return client.post(
        "/api/files/copy", json={"paths": ["hello.txt"], "destination": "docs"}
    )


def _call_move(client):
    return client.post(
        "/api/files/move", json={"paths": ["hello.txt"], "destination": "docs"}
    )


def _call_rename(client):
    return client.post(
        "/api/files/rename", json={"path": "hello.txt", "new_name": "renamed.txt"}
    )


def _call_mkdir(client):
    return client.post("/api/files/folder", json={"parent": "", "name": "newdir"})


def _call_delete(client):
    return client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})


def _call_restore(client):
    return client.post(
        "/api/trash/restore", json={"path": ".usb-vault-trash/any_item"}
    )


def _call_purge(client):
    return client.request(
        "DELETE",
        "/api/trash/permanent",
        json={"paths": [".usb-vault-trash/any_item"], "confirm": True},
    )


@pytest.mark.parametrize(
    "call",
    [
        _call_upload,
        _call_copy,
        _call_move,
        _call_rename,
        _call_mkdir,
        _call_delete,
        _call_restore,
        _call_purge,
    ],
    ids=["upload", "copy", "move", "rename", "mkdir", "delete", "restore", "purge"],
)
def test_write_operations_blocked_in_read_only(client, ro_device, call):
    before = snapshot(ro_device)
    res = call(client)
    assert res.status_code == 403, res.text
    body = res.json()
    assert body["success"] is False
    assert body["error"]["code"] == "read_only_mode"
    # not a single byte on the device changed
    assert snapshot(ro_device) == before


def test_reads_remain_available_in_read_only(client, ro_device):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/device/status").status_code == 200
    assert client.get("/api/device/storage").status_code == 200
    assert client.get("/api/files").status_code == 200
    assert client.get("/api/files", params={"path": "docs"}).status_code == 200
    assert (
        client.get("/api/files/download", params={"path": "hello.txt"}).status_code
        == 200
    )
    assert (
        client.get("/api/files/preview", params={"path": "media/photo.png"}).status_code
        == 200
    )
    assert client.get("/api/files/search", params={"q": "notes"}).status_code == 200
    assert client.get("/api/files/overview").status_code == 200
    assert client.get("/api/trash").status_code == 200
    assert client.post("/api/device/sync").status_code == 200  # metadata-only


def test_purge_still_requires_confirmation_even_when_writable(client, registered):
    # both gates exist independently: confirmation first…
    res = client.request(
        "DELETE",
        "/api/trash/permanent",
        json={"paths": [".usb-vault-trash/x"], "confirm": False},
    )
    assert res.status_code == 400
    assert "confirmation" in res.json()["error"]["message"]


# --------------------------------------------------------------------------- #
# 5. explicit write activation
# --------------------------------------------------------------------------- #
def test_explicit_activation_enables_writes(client, ro_device):
    # blocked before activation
    assert _call_upload(client).status_code == 403

    res = client.post("/api/device/write-mode", json={"enabled": True})
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["write_enabled"] is True
    assert data["read_only"] is False

    status = client.get("/api/device/status").json()["data"]
    assert status["write_enabled"] is True
    assert status["read_only"] is False

    # now the same operation succeeds
    res = _call_upload(client)
    assert res.status_code == 200
    assert (ro_device / "evil.txt").read_bytes() == b"x"


# --------------------------------------------------------------------------- #
# 6. global read-only toggle (both directions, persisted)
# --------------------------------------------------------------------------- #
def test_global_toggle_roundtrip(client, ro_device):
    def upload_status():
        return _call_upload(client).status_code

    assert upload_status() == 403  # default read-only

    client.post("/api/device/write-mode", json={"enabled": True})
    assert upload_status() == 200
    (ro_device / "evil.txt").unlink()

    client.post("/api/device/write-mode", json={"enabled": False})
    assert client.get("/api/device/status").json()["data"]["read_only"] is True
    assert upload_status() == 403
    assert not (ro_device / "evil.txt").exists()  # blocked write left nothing

    client.post("/api/device/write-mode", json={"enabled": True})
    assert upload_status() == 200


def test_activation_survives_reregistration(client, ro_device):
    client.post("/api/device/write-mode", json={"enabled": True})
    # re-register the same volume: activation is preserved, never reset silently
    res = client.post(
        "/api/device/register", json={"mount_path": str(ro_device), "device_name": "RO"}
    )
    assert res.status_code == 200
    assert client.get("/api/device/status").json()["data"]["write_enabled"] is True


def test_fresh_database_registration_defaults_to_read_only(client, ro_device):
    """A brand-new registration (fresh volume row) always starts read-only."""
    client.post("/api/device/write-mode", json={"enabled": True})
    assert client.get("/api/device/status").json()["data"]["write_enabled"] is True

    # wipe the registration row — simulates a different/new device appearing
    from app.database.session import SessionLocal
    from app.models.entities import Device

    db = SessionLocal()
    try:
        db.query(Device).delete()
        db.commit()
    finally:
        db.close()

    res = client.post(
        "/api/device/register", json={"mount_path": str(ro_device), "device_name": "New"}
    )
    assert res.status_code == 200
    assert client.get("/api/device/status").json()["data"]["write_enabled"] is False
    assert _call_upload(client).status_code == 403


# --------------------------------------------------------------------------- #
# 7. delete confirmation & reversibility
# --------------------------------------------------------------------------- #
def test_delete_is_reversible_and_never_destroys_content(client, registered):
    content = (registered / "hello.txt").read_bytes()
    res = client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    assert res.status_code == 200

    # original location empty, content byte-identical inside the on-USB bin
    assert not (registered / "hello.txt").exists()
    trash_files = list((registered / ".usb-vault-trash").glob("*hello.txt*"))
    assert len(trash_files) == 1
    assert trash_files[0].read_bytes() == content

    # and it can be restored (write access already activated by the fixture)
    trash = client.get("/api/trash").json()["data"]
    res = client.post("/api/trash/restore", json={"path": trash[0]["trash_path"]})
    assert res.status_code == 200
    assert (registered / "hello.txt").read_bytes() == content


# --------------------------------------------------------------------------- #
# 8. existing files are never overwritten silently
# --------------------------------------------------------------------------- #
def test_overwrite_requires_explicit_flag(client, registered):
    original = (registered / "hello.txt").read_bytes()

    # implicit conflict -> refused, original intact
    res = client.post(
        "/api/files/upload",
        data={"destination": ""},
        files=[("files", ("hello.txt", b"replacement", "text/plain"))],
    )
    assert res.status_code == 409
    assert (registered / "hello.txt").read_bytes() == original

    # copy onto an existing file -> refused
    (registered / "docs" / "hello.txt").write_bytes(b"other")
    res = client.post(
        "/api/files/copy", json={"paths": ["hello.txt"], "destination": "docs"}
    )
    assert res.json()["data"]["failed"] == 1
    assert (registered / "docs" / "hello.txt").read_bytes() == b"other"

    # ONLY an explicit overwrite flag replaces content
    res = client.post(
        "/api/files/upload",
        data={"destination": "", "overwrite": "true"},
        files=[("files", ("hello.txt", b"replacement", "text/plain"))],
    )
    assert res.status_code == 200
    assert (registered / "hello.txt").read_bytes() == b"replacement"


# --------------------------------------------------------------------------- #
# 9. USB disconnection during operations
# --------------------------------------------------------------------------- #
def test_disconnect_protection_takes_precedence_over_write_mode(client, registered):
    import shutil

    # write access is active
    assert client.get("/api/device/status").json()["data"]["write_enabled"] is True
    res = _call_upload(client)
    assert res.status_code == 200
    (registered / "evil.txt").unlink()

    hidden = registered.with_name(registered.name + "_unplugged")
    shutil.move(str(registered), str(hidden))
    try:
        # even with writes activated, a missing device blocks everything (503)
        res = _call_upload(client)
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "usb_disconnected"
        assert client.request(
            "DELETE", "/api/files", json={"paths": ["hello.txt"]}
        ).status_code == 503
        # the activation itself is not lost
        assert client.get("/api/device/status").json()["data"]["write_enabled"] is True
    finally:
        shutil.move(str(hidden), str(registered))

    # back online: still activated, operations work again
    assert client.get("/api/device/status").json()["data"]["state"] == "ready"
    assert _call_upload(client).status_code == 200


# --------------------------------------------------------------------------- #
# 10. metadata preservation
# --------------------------------------------------------------------------- #
def test_metadata_preserved_while_read_only_and_blocked(client, ro_device):
    # registration sync populated metadata
    files_before, trash_before = _db_counts()
    assert files_before >= 4

    # blocked mutations change nothing on disk or in the metadata
    assert _call_delete(client).status_code == 403
    assert _call_copy(client).status_code == 403
    files_after, trash_after = _db_counts()
    assert (files_after, trash_after) == (files_before, trash_before)

    # disconnect -> metadata is still preserved (never auto-pruned)
    import shutil

    hidden = ro_device.with_name(ro_device.name + "_unplugged")
    shutil.move(str(ro_device), str(hidden))
    try:
        assert client.get("/api/files").status_code == 503
        files_offline, trash_offline = _db_counts()
        assert (files_offline, trash_offline) == (files_before, trash_before)
    finally:
        shutil.move(str(hidden), str(ro_device))
