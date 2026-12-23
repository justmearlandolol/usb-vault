"""API validation, envelopes, preview safety and search."""
from __future__ import annotations


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    assert "device_state" in data


def test_validation_error_envelope(client):
    res = client.post("/api/files/rename", json={"path": "x"})  # missing new_name
    assert res.status_code == 400
    body = res.json()
    assert body["success"] is False
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["message"]


def test_validation_rejects_empty_paths_list(client, registered):
    res = client.post("/api/files/copy", json={"paths": [], "destination": ""})
    assert res.status_code == 400


def test_unknown_category_rejected(client, registered):
    res = client.get("/api/files", params={"category": "malicious"})
    assert res.status_code == 400


def test_preview_allowlist(client, registered):
    # allowed type streams with hardened headers
    res = client.get("/api/files/preview", params={"path": "media/photo.png"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("image/png")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert "attachment" not in res.headers["content-disposition"]

    # disallowed types are refused outright
    (registered / "page.html").write_text("<script>alert(1)</script>")
    (registered / "shell.sh").write_text("#!/bin/sh\nrm -rf /")
    for name in ("page.html", "shell.sh", "hello.txt"):
        res = client.get("/api/files/preview", params={"path": name})
        # txt IS previewable as text/plain; html/sh are not
        if name == "hello.txt":
            assert res.status_code == 200
            assert res.headers["content-type"].startswith("text/plain")
        else:
            assert res.status_code == 415


def test_download_of_directory_rejected(client, registered):
    res = client.get("/api/files/download", params={"path": "docs"})
    assert res.status_code == 400


def test_search(client, registered):
    res = client.get("/api/files/search", params={"q": "notes"})
    assert res.status_code == 200
    results = res.json()["data"]["results"]
    assert any(r["path"] == "docs/notes.txt" for r in results)

    res = client.get("/api/files/search", params={"q": "zzz-no-match"})
    assert res.json()["data"]["results"] == []


def test_overview_endpoint(client, registered):
    res = client.get("/api/files/overview")
    assert res.status_code == 200
    data = res.json()["data"]
    assert "recent" in data
    assert set(data["categories"]) == {"images", "videos", "documents", "downloads"}
    # photo.png counts as an image
    assert data["categories"]["images"] >= 1


def test_missing_required_param(client):
    res = client.get("/api/files/download")  # path required
    assert res.status_code == 400


def test_server_binds_loopback_only():
    from app.core.config import settings

    assert settings.host in ("127.0.0.1", "localhost", "::1")


def test_error_responses_do_not_leak_paths(client, registered):
    res = client.get("/api/files", params={"path": "does/not/exist"})
    assert res.status_code == 404
    body = res.text
    assert str(registered) not in body  # no absolute paths in errors
    assert "/home/" not in body
    assert "Traceback" not in body
