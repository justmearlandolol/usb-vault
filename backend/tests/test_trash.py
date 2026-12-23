"""Recycle bin: delete, list, restore, permanent deletion."""
from __future__ import annotations


def test_delete_moves_to_trash_not_permanent(client, registered):
    res = client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    assert res.status_code == 200
    assert res.json()["data"]["completed"] == 1

    # gone from browsing, but physically preserved inside the device
    entries = {e["name"] for e in client.get("/api/files").json()["data"]["entries"]}
    assert "hello.txt" not in entries
    trash_dir = registered / ".usb-vault-trash"
    assert trash_dir.is_dir()
    assert any(p.name.endswith("hello.txt") for p in trash_dir.iterdir())

    # original location is empty again
    assert not (registered / "hello.txt").exists()


def test_delete_folder_and_multi(client, registered):
    res = client.request(
        "DELETE", "/api/files", json={"paths": ["docs", "hello.txt"]}
    )
    body = res.json()["data"]
    assert body["completed"] == 2
    assert not (registered / "docs").exists()
    assert not (registered / "hello.txt").exists()

    trash = client.get("/api/trash").json()["data"]
    names = {t["filename"] for t in trash}
    assert names == {"docs", "hello.txt"}
    doc_item = next(t for t in trash if t["filename"] == "docs")
    assert doc_item["is_dir"] is True


def test_trash_hidden_from_file_listing(client, registered):
    client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    entries = {e["name"] for e in client.get("/api/files").json()["data"]["entries"]}
    assert ".usb-vault-trash" not in entries
    # and the trash path itself is not addressable through file APIs
    res = client.get("/api/files", params={"path": ".usb-vault-trash"})
    assert res.status_code == 400
    res = client.get(
        "/api/files/download",
        params={"path": ".usb-vault-trash/whatever"},
    )
    assert res.status_code == 400


def test_restore_item(client, registered):
    original_content = (registered / "docs" / "notes.txt").read_text()
    client.request("DELETE", "/api/files", json={"paths": ["docs/notes.txt"]})

    trash = client.get("/api/trash").json()["data"]
    assert len(trash) == 1
    item = trash[0]
    assert item["original_path"] == "docs/notes.txt"

    res = client.post("/api/trash/restore", json={"path": item["trash_path"]})
    assert res.status_code == 200
    restored = res.json()["data"]
    assert restored["restored_path"] == "docs/notes.txt"
    assert (registered / "docs" / "notes.txt").read_text() == original_content

    # record removed after restore
    assert client.get("/api/trash").json()["data"] == []


def test_restore_conflict(client, registered):
    client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    # recreate a file at the original location
    (registered / "hello.txt").write_text("someone else put this here")

    trash = client.get("/api/trash").json()["data"]
    res = client.post("/api/trash/restore", json={"path": trash[0]["trash_path"]})
    assert res.status_code == 409
    # the existing file is untouched
    assert (registered / "hello.txt").read_text() == "someone else put this here"
    # the trashed copy is still there
    assert len(client.get("/api/trash").json()["data"]) == 1


def test_restore_unknown_item_404(client, registered):
    res = client.post(
        "/api/trash/restore", json={"path": ".usb-vault-trash/ghost"}
    )
    assert res.status_code == 404


def test_purge_requires_confirmation(client, registered):
    client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    trash = client.get("/api/trash").json()["data"]
    path = trash[0]["trash_path"]

    res = client.request(
        "DELETE", "/api/trash/permanent", json={"paths": [path], "confirm": False}
    )
    assert res.status_code == 400
    assert len(client.get("/api/trash").json()["data"]) == 1  # still there

    res = client.request(
        "DELETE", "/api/trash/permanent", json={"paths": [path], "confirm": True}
    )
    assert res.status_code == 200
    assert res.json()["data"]["completed"] == 1
    assert client.get("/api/trash").json()["data"] == []
    # physically gone
    assert not list((registered / ".usb-vault-trash").glob("*hello.txt*"))


def test_purge_rejects_non_trash_paths(client, registered):
    res = client.request(
        "DELETE",
        "/api/trash/permanent",
        json={"paths": ["hello.txt"], "confirm": True},
    )
    assert res.status_code == 200
    assert res.json()["data"]["failed"] == 1
    assert (registered / "hello.txt").exists()  # untouched


def test_purge_folder_recursively(client, registered):
    client.request("DELETE", "/api/files", json={"paths": ["docs"]})
    trash = client.get("/api/trash").json()["data"]
    res = client.request(
        "DELETE",
        "/api/trash/permanent",
        json={"paths": [trash[0]["trash_path"]], "confirm": True},
    )
    assert res.json()["data"]["completed"] == 1
    assert not any((registered / ".usb-vault-trash").iterdir())


def test_delete_requires_existing_item(client, registered):
    res = client.request("DELETE", "/api/files", json={"paths": ["ghost.txt"]})
    body = res.json()["data"]
    assert body["failed"] == 1
    assert "does not exist" in body["results"][0]["error"]


def test_operations_are_recorded(client, registered):
    client.request("DELETE", "/api/files", json={"paths": ["hello.txt"]})
    from app.database.session import SessionLocal
    from app.models.entities import Operation

    db = SessionLocal()
    try:
        ops = db.query(Operation).filter(Operation.operation_type == "delete").all()
        assert len(ops) >= 1
        assert ops[0].status == "completed"
        assert ops[0].source_path == "hello.txt"
        assert ops[0].completed_at is not None
    finally:
        db.close()
