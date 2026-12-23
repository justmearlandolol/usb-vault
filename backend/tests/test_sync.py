"""PostgreSQL metadata synchronization."""
from __future__ import annotations

import hashlib

from app.database.session import SessionLocal
from app.models.entities import FileMeta


def _paths() -> set[str]:
    db = SessionLocal()
    try:
        return {r.relative_path for r in db.query(FileMeta).all()}
    finally:
        db.close()


def test_sync_indexes_existing_files(client, registered):
    res = client.post("/api/device/sync")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["indexed"] >= 4
    assert {"hello.txt", "docs/notes.txt", "media/photo.png"} <= _paths()


def test_sync_detects_new_and_removed_files(client, registered):
    client.post("/api/device/sync")

    # created outside the API (e.g. by another program on the USB)
    (registered / "docs" / "added-later.txt").write_text("later")
    res = client.post("/api/device/sync")
    assert res.json()["data"]["indexed"] >= 5
    assert "docs/added-later.txt" in _paths()

    # removed outside the API
    (registered / "docs" / "added-later.txt").unlink()
    res = client.post("/api/device/sync")
    assert res.json()["data"]["removed"] >= 1
    assert "docs/added-later.txt" not in _paths()


def test_sync_never_modifies_file_contents(client, registered):
    target = registered / "docs" / "notes.txt"
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    mtime_before = target.stat().st_mtime_ns

    client.post("/api/device/sync")
    client.post("/api/device/sync")

    assert hashlib.sha256(target.read_bytes()).hexdigest() == before
    assert target.stat().st_mtime_ns == mtime_before  # not even touched


def test_sync_metadata_fields(client, registered):
    client.post("/api/device/sync")
    db = SessionLocal()
    try:
        row = (
            db.query(FileMeta)
            .filter(FileMeta.relative_path == "docs/notes.txt")
            .first()
        )
        assert row is not None
        assert row.filename == "notes.txt"
        assert row.extension == "txt"
        assert row.is_dir is False
        assert row.file_size == len("some notes")
        assert row.mime_type is not None
        assert row.indexed_at is not None
        assert row.modified_at is not None
        assert row.device_id is not None
    finally:
        db.close()


def test_sync_records_operation(client, registered):
    client.post("/api/device/sync")
    from app.models.entities import Operation

    db = SessionLocal()
    try:
        ops = db.query(Operation).filter(Operation.operation_type == "sync").all()
        assert len(ops) >= 1
        assert ops[-1].status == "completed"
    finally:
        db.close()


def test_sync_blocked_when_disconnected(client, registered):
    import shutil

    hidden = registered.with_name(registered.name + "_gone")
    shutil.move(str(registered), str(hidden))
    try:
        res = client.post("/api/device/sync")
        assert res.status_code == 503
        # metadata preserved, not wiped
        assert "hello.txt" in _paths()
    finally:
        shutil.move(str(hidden), str(registered))
