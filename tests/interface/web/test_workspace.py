"""Uploaded names and contents, and the job folders' clean-up."""

import os
import time
from pathlib import Path

import pytest

from max_cli.common.exceptions import ValidationError
from max_cli.interface.web import workspace


@pytest.mark.parametrize(
    "sent, stored",
    [
        ("photo.JPG", "photo.jpg"),
        ("../../evil.png", "evil.png"),
        ("..\\..\\evil.png", "evil.png"),
        ("C:\\Windows\\a.pdf", "a.pdf"),
        ("/etc/a.pdf", "a.pdf"),
        ("..", "file"),
        ("", "file"),
        ("a\x00b\r\n.png", "ab.png"),
        ("a\u202egnp.png", "agnp.png"),  # text turned right to left
        ("CON.png", "_CON.png"),
        ("con.x.png", "_con.x.png"),
        ("a.png. . ", "a.png"),
        ("a:stream.png", "astream.png"),
        ("صورة.png", "صورة.png"),
        ("x" * 300 + ".png", "x" * 100 + ".png"),
    ],
)
def test_names_are_made_safe(sent, stored):
    assert workspace.clean_name(sent) == stored


@pytest.mark.parametrize(
    "name", ["a.svg", "a.exe", "a", "a.m3u8", "a.txt", "a.pdf.html"]
)
def test_other_types_are_refused(name):
    with pytest.raises(ValidationError):
        workspace.accepted_kind(name)


@pytest.mark.parametrize(
    "content", [b"%!PS-Adobe-3.0 EPSF", b"<svg></svg>", b"MZ", b"", b"%PDF-1.7"]
)
def test_an_image_must_hold_an_image(tmp_path, content):
    path = tmp_path / "a.png"
    path.write_bytes(content)
    with pytest.raises(ValidationError):
        workspace.check_content(path, "image")


def test_real_files_pass(dummy_image, dummy_image_png, dummy_pdf):
    workspace.check_content(dummy_image, "image")
    workspace.check_content(dummy_image_png, "image")
    workspace.check_content(dummy_pdf, "pdf")
    with pytest.raises(ValidationError):
        workspace.check_content(dummy_image, "pdf")


def test_a_full_disk_refuses_the_upload(monkeypatch):
    usage = type("Usage", (), {"free": workspace.FREE_SPACE_LEFT + 10})()
    monkeypatch.setattr(workspace.shutil, "disk_usage", lambda path: usage)
    workspace.check_space(5)
    with pytest.raises(ValidationError, match="full"):
        workspace.check_space(6)


def test_is_inside(tmp_path):
    assert workspace.is_inside(tmp_path / "0" / "a.png", tmp_path)
    assert not workspace.is_inside(tmp_path / ".." / "a.png", tmp_path)
    assert not workspace.is_inside(tmp_path, tmp_path)


def test_only_job_folders_can_be_removed(tmp_path):
    for folder in (tmp_path, workspace.web_root(), workspace.web_root() / "notes"):
        with pytest.raises(ValueError):
            workspace.remove_job_folder(folder)


def _age(folder: Path) -> None:
    old = time.time() - workspace.KEEP_SECONDS - 60
    os.utime(folder, (old, old))


def test_the_sweep_takes_only_old_job_folders():
    old, kept, fresh = (workspace.new_job_folder() for _ in range(3))
    other = workspace.web_root() / "my own folder"
    other.mkdir()
    for folder in (old, kept, other):
        _age(folder)

    workspace.sweep(frozenset({kept}))

    assert not old.exists()
    assert kept.exists() and fresh.exists() and other.exists()


@pytest.mark.parametrize(
    "content",
    [
        b"\0\0\0\x20ftypisom",
        b"\x1aE\xdf\xa3",
        b"RIFF1234AVI ",
        b"RIFF1234WAVE",
        b"\xff\xfb\x90",
        b"OggS",
        b"fLaC",
        b"ID3\x04\0\0\0\0\0\x02xx\0\0\xff\xfb",
    ],
)
def test_media_files_pass(tmp_path, content):
    path = tmp_path / "a.mp3"
    path.write_bytes(content)
    workspace.check_content(path, "audio")


@pytest.mark.parametrize(
    "content",
    [
        b"#EXTM3U\nfile:///etc/passwd",
        b"ffconcat version 1.0\nfile /etc/passwd",
        b"ID3\x04\0\0\0\0\0\0#EXTM3U\n",  # FFmpeg skips the tag
        b"ID3\x04\0\0\0\0\0\x02xx\0\0#EXTM3U\n",
        b"RIFF1234WEBP",
        b"\xff\xfbaaaaaaaa<MPD xmlns=",  # a playlist inside an MP3's first bytes
        b"<?xml",
        b"\xff",
        b"",
    ],
)
def test_a_playlist_is_no_video(tmp_path, content):
    path = tmp_path / "a.mp4"
    path.write_bytes(content)
    with pytest.raises(ValidationError):
        workspace.check_content(path, "video")


def test_postscript_is_no_picture(tmp_path):
    """Pillow hands PostScript to Ghostscript."""
    path = tmp_path / "a.jpg"
    path.write_bytes(b"%!PSftyp\n%!PS-Adobe-3.0 EPSF-3.0\n")
    with pytest.raises(ValidationError):
        workspace.check_content(path, "image")


def test_long_names_fit_every_system():
    name = workspace.clean_name("\u6587" * 200 + ".pdf")
    assert name.endswith(".pdf") and len(name.encode("utf-8")) < 200


def test_messages_name_no_folder(tmp_path):
    from max_cli.interface.web.run_job import without_folder

    folder = tmp_path / "job"
    path = folder / "0" / "a.pdf"
    for text in (str(path), repr(str(path)), path.as_posix()):
        assert (
            without_folder(f"can't open {text}", folder).strip("'\"").endswith("a.pdf")
        )
        assert tmp_path.name not in without_folder(text, folder)
