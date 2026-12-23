"""Regression tests: DetachedInstanceError in the device status pipeline.

Reproduces the reported failure

    sqlalchemy.orm.exc.DetachedInstanceError
    api/device.py -> device_service.get_status -> runtime.status
    failing: current_identity.volume_identifier != device.volume_identifier

Root cause: the runtime used to hold a live SQLAlchemy ORM instance whose
session lifecycle it did not control — once the owning session expired the
instance (rollback / session-synced UPDATE) and closed, every subsequent
status poll raised DetachedInstanceError.

The fix: the runtime stores an immutable ``DeviceSnapshot`` of plain scalar
values copied while the session is active. These tests prove:

* the exact DetachedInstanceError mechanism still exists for raw ORM
  instances (documenting the reproduced hazard),
* the runtime/status pipeline is immune to it,
* registered / connected / disconnected / identity-mismatch / reconnection
  behavior is preserved,
* backend faults are classified as ``backend_error`` — never as a physical
  USB disconnection.
"""
from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm.exc import DetachedInstanceError

from app.services.runtime import DeviceSnapshot, runtime


def _status_ok(client) -> dict:
    res = client.get("/api/device/status")
    assert res.status_code == 200, res.text
    return res.json()["data"]


# --------------------------------------------------------------------------- #
# structural guarantee: immutable snapshot, never an ORM instance
# --------------------------------------------------------------------------- #
def test_runtime_holds_immutable_snapshot_not_orm_instance(client, registered):
    snap = runtime.device
    assert isinstance(snap, DeviceSnapshot), "runtime must store a snapshot"
    # frozen: accidental mutation raises immediately instead of corrupting
    with pytest.raises(FrozenInstanceError):
        snap.volume_identifier = "hacked"  # type: ignore[misc]
    # the snapshot still carries everything status() needs
    assert snap.volume_identifier
    assert snap.mount_path
    assert snap.id is not None


def test_attach_converts_orm_instance_immediately(client, registered):
    """ORM instances are copied at attach time, while the session is active."""
    from app.database.session import SessionLocal
    from app.models.entities import Device

    db = SessionLocal()
    try:
        row = db.query(Device).filter(Device.is_active.is_(True)).first()
        assert row is not None
        runtime.attach(row)  # session active here
        assert isinstance(runtime.device, DeviceSnapshot)
    finally:
        db.close()
    # after the session is gone, status() still works — it never touches ORM
    assert _status_ok(client)["state"] == "ready"


# --------------------------------------------------------------------------- #
# the reported failure, reproduced: expired + detached ORM instance
# --------------------------------------------------------------------------- #
def test_expired_detached_orm_access_raises_but_api_is_immune(client, registered):
    from app.database.session import SessionLocal
    from app.models.entities import Device

    # Build the exact hazardous object the runtime used to hold:
    db = SessionLocal()
    row = db.get(Device, runtime.device.id)
    assert row is not None
    db.expire(row)      # what a rollback / session-synced UPDATE does
    db.close()          # ...then the request-scoped session closes
    assert row._sa_instance_state.detached

    # The reported failure mode — reproduced verbatim:
    with pytest.raises(DetachedInstanceError):
        _ = row.volume_identifier  # the exact failing expression's attribute

    # The API pipeline is immune: it reads only the immutable snapshot.
    for _ in range(10):
        data = _status_ok(client)
        assert data["state"] == "ready"
        assert data["volume_identifier"]


def test_status_after_owning_session_expires_and_closes(client, registered):
    """THE regression: attach from an ORM row, then poison it exactly the way
    the old code could be poisoned (expire + session close). The runtime must
    have snapshotted the scalars at attach time and remain fully functional.

    On the pre-fix code this failed with DetachedInstanceError at
    ``device.volume_identifier`` inside runtime.status().
    """
    from app.database.session import SessionLocal
    from app.models.entities import Device

    db = SessionLocal()
    row = db.get(Device, runtime.device.id)
    assert row is not None
    runtime.attach(row)   # new code: converts to snapshot immediately
    db.expire(row)        # the poisoning event (rollback/UPDATE-sync does this)
    db.close()            # ...then the owning session is gone

    for _ in range(10):
        data = _status_ok(client)
        assert data["state"] == "ready"
        assert data["volume_identifier"]


def test_status_after_failure_during_registration(client, app, usb_root):
    """Regression: an exception after attach (mid-request rollback) must not
    poison the runtime — previously this left an expired detached instance
    and every later status poll raised DetachedInstanceError."""
    import sqlalchemy as sa

    def failing_sync(db):
        db.execute(sa.text("SELECT 1"))  # opens a transaction on the session
        raise RuntimeError("simulated metadata-sync crash")  # rollback at request end

    # first: healthy registration so the device exists
    res = client.post(
        "/api/device/register", json={"mount_path": str(usb_root), "device_name": "T"}
    )
    assert res.status_code == 200

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.api.device.sync_service.sync_metadata", failing_sync)
        # raise_server_exceptions=False: the crash is unhandled by design —
        # what matters is that the *next* status call still works.
        crashing = TestClient(app, raise_server_exceptions=False)
        res = crashing.post("/api/device/register", json={"mount_path": str(usb_root)})
        assert res.status_code == 500  # registration request failed

    # status must keep working (old code: 500 DetachedInstanceError here)
    data = _status_ok(client)
    assert data["state"] == "ready"


# --------------------------------------------------------------------------- #
# session lifecycle: closure, rollback churn, repeated polling
# --------------------------------------------------------------------------- #
def test_status_after_database_session_closure(client, registered):
    """Sessions are request-scoped and closed; status must survive that, and
    even a full connection-pool recycle must not break it."""
    from app.database.session import engine

    assert _status_ok(client)["state"] == "ready"
    engine.dispose()  # recycle every pooled connection
    for _ in range(5):
        assert _status_ok(client)["state"] == "ready"


def test_repeated_status_polling(client, registered):
    states = set()
    for i in range(25):
        data = _status_ok(client)
        states.add(data["state"])
        # interleave other reads to churn sessions between polls
        if i % 5 == 0:
            assert client.get("/api/files").status_code == 200
            assert client.get("/api/health").status_code == 200
    assert states == {"ready"}


def test_status_survives_external_session_rollback_churn(client, registered):
    """Other sessions rolling back / expiring the same row never affect the
    runtime snapshot."""
    from app.database.session import SessionLocal
    from app.models.entities import Device

    for _ in range(3):
        db = SessionLocal()
        row = db.get(Device, runtime.device.id)
        assert row is not None
        db.rollback()   # expires everything in THIS session
        db.close()
    for _ in range(5):
        assert _status_ok(client)["state"] == "ready"


# --------------------------------------------------------------------------- #
# state-machine behavior preserved: registered / connected / disconnected /
# identity mismatch / reconnection
# --------------------------------------------------------------------------- #
def test_registered_and_connected_status(client, registered):
    data = _status_ok(client)
    assert data["state"] == "ready"
    assert data["registered"] is True
    assert data["identity_matches"] is True
    assert data["usage"]["total"] > 0
    assert data["write_enabled"] is True  # 'registered' fixture activates


def test_disconnected_status_and_reconnection(client, registered):
    import shutil

    hidden = registered.with_name(registered.name + "_unplugged")
    shutil.move(str(registered), str(hidden))
    try:
        data = _status_ok(client)
        assert data["state"] == "disconnected"
        assert data["registered"] is True  # still registered, just offline
        # filesystem ops refuse with 503 — never treated as an empty dir
        assert client.get("/api/files").status_code == 503
        # backend still answers correctly while "disconnected"
        assert _status_ok(client)["state"] == "disconnected"
    finally:
        shutil.move(str(hidden), str(registered))

    data = _status_ok(client)  # reconnection
    assert data["state"] == "ready"
    assert data["identity_matches"] is True
    assert client.get("/api/files").status_code == 200


def test_identity_mismatch_state_preserved(client, registered):
    from dataclasses import replace

    snap = runtime.device
    original = snap.volume_identifier
    runtime.attach(replace(snap, volume_identifier="uuid:another-volume"))
    try:
        data = _status_ok(client)
        assert data["state"] == "identity_mismatch"
        assert data["identity_matches"] is False
        assert client.get("/api/files").status_code == 409
    finally:
        runtime.attach(replace(runtime.device, volume_identifier=original))
    assert _status_ok(client)["state"] == "ready"


# --------------------------------------------------------------------------- #
# requirement: backend faults are NEVER classified as physical disconnection
# --------------------------------------------------------------------------- #
def test_backend_error_is_not_classified_as_disconnect(client, registered, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated backend failure inside status()")

    monkeypatch.setattr(runtime, "status", boom)
    res = client.get("/api/device/status")
    assert res.status_code == 500
    err = res.json()["error"]
    assert err["code"] == "backend_error"
    assert err["code"] != "usb_disconnected"  # never misclassified
    assert "disconnected" not in err["message"].lower()
    monkeypatch.undo()

    # after the fault clears, the device is still genuinely ready
    assert _status_ok(client)["state"] == "ready"


def test_status_endpoint_validation_still_safe(client, registered):
    # unrelated: the endpoint itself never leaks internals on any path
    res = client.get("/api/device/status")
    assert "Traceback" not in res.text
    assert "DetachedInstanceError" not in res.text
