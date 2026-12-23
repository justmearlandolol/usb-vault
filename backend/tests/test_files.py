"""File operations: upload, download, copy, move, rename, folders, listing."""
from __future__ import annotations

import hashlib


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ----- listing ------------------------------------------------------------ #
def test_list_root(client, registered):
    data = client.get("/api/files").json()["data"]
    names = {e["name"] for e in data["entries"]}
    assert {"docs", "media", "hello.txt"} <= names
    # internal folders never show up
    assert ".usb-vault-trash" not in names
    # folders sort before files
    kinds = [e["is_dir"] for e in data["entries"]]
    assert kinds == sorted(kinds, reverse=True)


def test_list_subfolder_and_breadcrumbs(client, registered):
    data = client.get("/api/files", params={"path": "docs"}).json()["data"]
    assert data["path"] == "docs"
    assert data["parent"] == ""
    assert [c["path"] for c in data["breadcrumbs"]] == ["", "docs"]
    assert [e["name"] for e in data["entries"]] == ["notes.txt"]


def test_list_missing_folder_404(client, registered):
    res = client.get("/api/files", params={"path": "no-such-dir"})
    assert res.status_code == 404


def test_sort_by_size(client, registered):
    (registered / "big.bin").write_bytes(b"x" * 10_000)
    data = client.get(
        "/api/files", params={"sort_by": "size", "order": "desc"}
    ).json()["data"]
    files = [e for e in data["entries"] if not e["is_dir"]]
    assert files[0]["name"] == "big.bin"
    sizes = [e["size"] for e in files]
    assert sizes == sorted(sizes, reverse=True)


def test_metadata(client, registered):
    res = client.get("/api/files/metadata", params={"path": "hello.txt"})
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["name"] == "hello.txt"
    assert data["size"] == len("hello vault")
    assert data["is_dir"] is False


# ----- upload ------------------------------------------------------------- #
def test_upload_and_verify_content(client, registered):
    payload = b"upload payload " * 5000  # ~75 KB, multi-chunk
    res = client.post(
        "/api/files/upload",
        data={"destination": ""},
        files=[("files", ("payload.bin", payload, "application/octet-stream"))],
    )
    assert res.status_code == 200, res.text
    saved = res.json()["data"]["entries"][0]
    assert saved["path"] == "payload.bin"
    assert saved["size"] == len(payload)

    on_disk = (registered / "payload.bin").read_bytes()
    assert _sha(on_disk) == _sha(payload)


def test_upload_to_subfolder(client, registered):
    res = client.post(
        "/api/files/upload",
        data={"destination": "docs"},
        files=[("files", ("inner.txt", b"inner content", "text/plain"))],
    )
    assert res.status_code == 200
    assert (registered / "docs" / "inner.txt").read_text() == "inner content"


def test_upload_conflict_and_overwrite(client, registered):
    res = client.post(
        "/api/files/upload",
        data={"destination": ""},
        files=[("files", ("hello.txt", b"new", "text/plain"))],
    )
    assert res.status_code == 409  # explicit conflict, no silent overwrite
    assert (registered / "hello.txt").read_text() == "hello vault"

    res = client.post(
        "/api/files/upload",
        data={"destination": "", "overwrite": "true"},
        files=[("files", ("hello.txt", b"new", "text/plain"))],
    )
    assert res.status_code == 200
    assert (registered / "hello.txt").read_bytes() == b"new"


def test_upload_sanitizes_path_filename(client, registered):
    res = client.post(
        "/api/files/upload",
        data={"destination": ""},
        files=[("files", ("../../escape.txt", b"nope", "text/plain"))],
    )
    assert res.status_code == 200
    assert (registered / "escape.txt").exists()
    assert not (registered.parent / "escape.txt").exists()


def test_upload_into_missing_folder_404(client, registered):
    res = client.post(
        "/api/files/upload",
        data={"destination": "missing"},
        files=[("files", ("a.txt", b"a", "text/plain"))],
    )
    assert res.status_code == 404


# ----- download ----------------------------------------------------------- #
def test_download_roundtrip(client, registered):
    res = client.get("/api/files/download", params={"path": "docs/notes.txt"})
    assert res.status_code == 200
    assert res.content == b"some notes"
    assert "attachment" in res.headers["content-disposition"]
    assert res.headers["x-content-type-options"] == "nosniff"


def test_download_range(client, registered):
    payload = bytes(range(256)) * 40  # 10240 bytes
    (registered / "ranged.bin").write_bytes(payload)

    res = client.get(
        "/api/files/download",
        params={"path": "ranged.bin"},
        headers={"Range": "bytes=0-9"},
    )
    assert res.status_code == 206
    assert res.headers["content-range"] == f"bytes 0-9/{len(payload)}"
    assert res.content == payload[:10]

    res = client.get(
        "/api/files/download",
        params={"path": "ranged.bin"},
        headers={"Range": "bytes=100-"},
    )
    assert res.status_code == 206
    assert res.content == payload[100:]

    # unsatisfiable range
    res = client.get(
        "/api/files/download",
        params={"path": "ranged.bin"},
        headers={"Range": "bytes=999999-"},
    )
    assert res.status_code == 416


def test_download_missing_404(client, registered):
    assert (
        client.get("/api/files/download", params={"path": "ghost.txt"}).status_code
        == 404
    )


# ----- copy / move -------------------------------------------------------- #
def test_copy_file_integrity(client, registered):
    payload = b"C" * 300_000  # crosses copy chunk size
    (registered / "docs" / "big.dat").write_bytes(payload)

    res = client.post(
        "/api/files/copy",
        json={"paths": ["docs/big.dat"], "destination": "media"},
    )
    assert res.status_code == 200
    body = res.json()["data"]
    assert body["completed"] == 1 and body["failed"] == 0

    copied = registered / "media" / "big.dat"
    assert copied.exists()
    assert _sha(copied.read_bytes()) == _sha(payload)
    # source preserved
    assert (registered / "docs" / "big.dat").exists()


def test_copy_folder_recursive(client, registered):
    (registered / "docs" / "sub").mkdir()
    (registered / "docs" / "sub" / "deep.txt").write_text("deep")

    # copying onto itself is a conflict, not a silent overwrite
    res = client.post(
        "/api/files/copy", json={"paths": ["docs"], "destination": ""}
    )
    assert res.json()["data"]["failed"] == 1
    assert (registered / "docs" / "sub" / "deep.txt").exists()

    res = client.post(
        "/api/files/copy", json={"paths": ["docs"], "destination": "media"}
    )
    body = res.json()["data"]
    assert body["completed"] == 1
    assert (registered / "media" / "docs" / "sub" / "deep.txt").read_text() == "deep"
    assert (registered / "docs" / "sub" / "deep.txt").exists()


def test_copy_conflict_is_reported_not_overwritten(client, registered):
    (registered / "media" / "hello.txt").write_text("existing")
    res = client.post(
        "/api/files/copy", json={"paths": ["hello.txt"], "destination": "media"}
    )
    body = res.json()["data"]
    assert body["failed"] == 1
    assert "already exists" in body["results"][0]["error"]
    assert (registered / "media" / "hello.txt").read_text() == "existing"


def test_move_integrity(client, registered):
    payload = b"M" * 150_000
    (registered / "movable.dat").write_bytes(payload)

    res = client.post(
        "/api/files/move", json={"paths": ["movable.dat"], "destination": "docs"}
    )
    assert res.json()["data"]["completed"] == 1

    moved = registered / "docs" / "movable.dat"
    assert moved.exists()
    assert _sha(moved.read_bytes()) == _sha(payload)
    assert not (registered / "movable.dat").exists()  # source removed only after success


def test_move_rejected_into_own_subfolder(client, registered):
    res = client.post(
        "/api/files/move", json={"paths": ["docs"], "destination": "docs"}
    )
    # destination docs/docs would be inside source — rejected
    assert res.json()["data"]["failed"] == 1
    assert (registered / "docs").exists()


def test_multi_select_copy_move(client, registered):
    (registered / "a.txt").write_text("A")
    (registered / "b.txt").write_text("B")
    res = client.post(
        "/api/files/copy",
        json={"paths": ["a.txt", "b.txt"], "destination": "docs"},
    )
    body = res.json()["data"]
    assert body["completed"] == 2
    assert (registered / "docs" / "a.txt").read_text() == "A"
    assert (registered / "docs" / "b.txt").read_text() == "B"

    res = client.post(
        "/api/files/move",
        json={"paths": ["docs/a.txt", "docs/b.txt"], "destination": "media"},
    )
    assert res.json()["data"]["completed"] == 2
    assert not (registered / "docs" / "a.txt").exists()
    assert (registered / "media" / "a.txt").exists()


# ----- rename / mkdir ----------------------------------------------------- #
def test_rename(client, registered):
    res = client.post(
        "/api/files/rename", json={"path": "hello.txt", "new_name": "greeting.txt"}
    )
    assert res.status_code == 200
    assert (registered / "greeting.txt").exists()
    assert not (registered / "hello.txt").exists()


def test_rename_conflict(client, registered):
    res = client.post(
        "/api/files/rename", json={"path": "hello.txt", "new_name": "docs"}
    )
    assert res.status_code == 409


def test_rename_invalid_name(client, registered):
    res = client.post(
        "/api/files/rename", json={"path": "hello.txt", "new_name": "bad/name"}
    )
    assert res.status_code == 400


def test_create_folder(client, registered):
    res = client.post(
        "/api/files/folder", json={"parent": "", "name": "new-folder"}
    )
    assert res.status_code == 200
    assert (registered / "new-folder").is_dir()

    # nested creation
    res = client.post(
        "/api/files/folder", json={"parent": "new-folder", "name": "nested"}
    )
    assert res.status_code == 200
    assert (registered / "new-folder" / "nested").is_dir()


def test_create_folder_conflict(client, registered):
    res = client.post("/api/files/folder", json={"parent": "", "name": "docs"})
    assert res.status_code == 409


def test_create_folder_missing_parent(client, registered):
    res = client.post("/api/files/folder", json={"parent": "ghost", "name": "x"})
    assert res.status_code == 404
