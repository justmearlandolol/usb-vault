"""Path traversal, symlink escape and filename validation (unit tests)."""
from __future__ import annotations

import os

import pytest

from app.core import security
from app.core.exceptions import PathNotFoundError, PathValidationError


@pytest.mark.parametrize(
    "bad",
    [
        "../etc/passwd",
        "/etc/passwd",
        "a/../../b",
        "..",
        "../",
        "C:\\Windows\\system32",
        "\\\\server\\share",
        "docs/\x00/null",
        "docs/\nnewline",
    ],
)
def test_normalize_rejects_traversal_and_absolute(bad):
    with pytest.raises(PathValidationError):
        security.normalize_relative_path(bad)


def test_normalize_accepts_valid_paths():
    assert security.normalize_relative_path("") == ""
    assert security.normalize_relative_path(None) == ""
    assert security.normalize_relative_path("./docs/report.pdf") == "docs/report.pdf"
    assert security.normalize_relative_path("a\\b") == "a/b"
    assert security.normalize_relative_path(" photos/img.jpg ") == "photos/img.jpg"


@pytest.mark.parametrize(
    "name",
    ["..", ".", "a/b", "a\\b", "", "   ", "CON", "nul.txt", "COM1", "LPT9",
     "bad\x00name", "endswith."],
)
def test_validate_filename_rejects(name):
    with pytest.raises(PathValidationError):
        security.validate_filename(name)


def test_validate_filename_accepts_normal_names():
    assert security.validate_filename("My Report.pdf") == "My Report.pdf"
    assert security.validate_filename(".hidden-ok") == ".hidden-ok"
    assert security.validate_filename("archive.tar.gz") == "archive.tar.gz"


def test_resolve_within_root_valid(tmp_path):
    (tmp_path / "sub").mkdir()
    f = tmp_path / "sub" / "f.txt"
    f.write_text("x")
    resolved = security.resolve_within_root(tmp_path, "sub/f.txt", must_exist=True)
    assert resolved == f.resolve()


def test_resolve_within_root_blocks_parent_traversal(tmp_path):
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("secret")
    with pytest.raises(PathValidationError):
        security.resolve_within_root(tmp_path, "../outside.txt")


def test_resolve_within_root_blocks_absolute(tmp_path):
    with pytest.raises(PathValidationError):
        security.resolve_within_root(tmp_path, str(tmp_path.parent / "outside.txt"))


def test_resolve_missing_root_raises_not_found(tmp_path):
    with pytest.raises(PathNotFoundError):
        security.resolve_within_root(tmp_path / "does-not-exist", "x")


def test_symlink_escape_blocked(tmp_path):
    root = tmp_path / "usb"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret")
    os.symlink(outside, root / "escape")

    # directory symlink pointing outside the root
    with pytest.raises(PathValidationError):
        security.resolve_within_root(root, "escape", must_exist=True)
    with pytest.raises(PathValidationError):
        security.resolve_within_root(root, "escape/secret.txt", must_exist=True)

    # file symlink pointing outside the root
    os.symlink(outside / "secret.txt", root / "leak.txt")
    with pytest.raises(PathValidationError):
        security.resolve_within_root(root, "leak.txt", must_exist=True)


def test_symlink_inside_root_allowed(tmp_path):
    root = tmp_path / "usb"
    (root / "real").mkdir(parents=True)
    (root / "real" / "f.txt").write_text("ok")
    os.symlink(root / "real", root / "alias")
    resolved = security.resolve_within_root(root, "alias/f.txt", must_exist=True)
    assert resolved == (root / "real" / "f.txt").resolve()


def test_broken_symlink_is_not_found(tmp_path):
    root = tmp_path / "usb"
    root.mkdir()
    os.symlink(root / "missing-target", root / "broken")
    with pytest.raises(PathNotFoundError):
        security.resolve_within_root(root, "broken", must_exist=True)


def test_preview_media_type_allowlist():
    assert security.preview_media_type("a.jpg") == "image/jpeg"
    assert security.preview_media_type("a.PNG") == "image/png"
    assert security.preview_media_type("v.mp4") == "video/mp4"
    assert security.preview_media_type("t.txt").startswith("text/plain")
    assert security.preview_media_type("p.pdf") == "application/pdf"
    # dangerous types are never previewable
    assert security.preview_media_type("evil.html") is None
    assert security.preview_media_type("evil.svg") is None
    assert security.preview_media_type("shell.sh") is None
    assert security.preview_media_type("noext") is None
