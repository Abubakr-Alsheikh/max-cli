"""The folders web jobs work in: `~/.max_cli/web/<job>/<file number>/<name>`.

Each uploaded file gets a numbered folder of its own. Two files may share a
name, and a result named after one file can't replace another. Max works only
on these copies.
"""

import logging
import re
import secrets
import shutil
import time
import unicodedata
from pathlib import Path, PurePosixPath

from max_cli.common.exceptions import ValidationError
from max_cli.common.file_kinds import AUDIO, IMAGE, KIND_SUFFIXES, PDF, VIDEO, kind_of

logger = logging.getLogger(__name__)

KEEP_SECONDS = 24 * 60 * 60
JOB_ID_BYTES = 16
JOB_ID = re.compile(r"[A-Za-z0-9_-]{22}")
MAX_STEM_BYTES = 100  # Linux takes 255 for a name, Windows 260 for a path
NOT_IN_NAMES = '<>:"|?*'
WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"{port}{number}" for port in ("com", "lpt") for number in range(10)}
)
FREE_SPACE_LEFT = 2_000_000_000  # what a job leaves free on the disk
SPACE_PER_BYTE = 2  # room for the upload and a result as large

# SVG can point at other files, which the program drawing it may read.
# TGA has no signature to check.
REFUSED_SUFFIXES = frozenset({".svg", ".tga"})
ACCEPTED_KINDS = (IMAGE, PDF, VIDEO, AUDIO)
SIGNATURE_BYTES = 1024
# How each image type starts. Pillow goes by a file's content and not its
# name, and it hands PostScript to Ghostscript: let only these through.
IMAGE_STARTS = (
    b"\xff\xd8\xff",  # JPEG
    b"\x89PNG\r\n\x1a\n",
    b"GIF8",
    b"BM",
    b"II*\x00",  # TIFF
    b"MM\x00*",
    b"\x00\x00\x01\x00",  # ICO
    b"8BPS",  # PSD
)
WEBP_MARKS = (b"RIFF", b"WEBP")  # at bytes 0 and 8
# AVIF and HEIC: the size of their first box, then its name. Without the size,
# "%!PSftyp" would pass, and that's PostScript.
HEIF_START = b"\0\0\0"
HEIF_MARK = b"ftyp"  # at byte 4
PDF_MARK = b"%PDF-"
# Video and audio files, by their first bytes. FFmpeg goes by content too: a
# text file named song.mp3 can be a playlist that points at other files.
MEDIA_STARTS = (
    b"\x1aE\xdf\xa3",  # MKV, WebM
    b"FLV",
    b"\x30\x26\xb2\x75",  # WMV, WMA
    b"fLaC",
    b"OggS",
)
RIFF_TYPES = (b"AVI ", b"WAVE")  # at byte 8
MP4_MARKS = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")  # at byte 4
# Playlists FFmpeg looks for anywhere in a file's first text, so one can hide
# behind the start of a video.
PLAYLIST_MARKS = (b"<MPD", b"<CompositionPlaylist")
PLAYLIST_SEARCH_BYTES = 1024 * 1024
ID3_MARK = b"ID3"
ID3_HEADER_BYTES = 10


ARTICLES = {IMAGE: "an image", VIDEO: "a video", AUDIO: "an audio file"}


def web_root() -> Path:
    # Resolved: operations resolve their paths, and results are checked
    # against this one.
    return (Path.home() / ".max_cli" / "web").resolve()


def new_job_folder() -> Path:
    folder = web_root() / secrets.token_urlsafe(JOB_ID_BYTES)
    folder.mkdir(parents=True)
    return folder


def clean_name(name: str) -> str:
    """A file name safe to create on any system, from one a browser sent."""
    last = PurePosixPath(name.replace("\\", "/")).name
    kept = "".join(
        char
        for char in unicodedata.normalize("NFC", last)
        if char not in NOT_IN_NAMES and not unicodedata.category(char).startswith("C")
    ).strip(" .")
    suffix = PurePosixPath(kept).suffix
    stem = kept[: len(kept) - len(suffix)].strip(" .")
    stem = stem.encode("utf-8")[:MAX_STEM_BYTES].decode("utf-8", "ignore") or "file"
    if stem.split(".")[0].strip().lower() in WINDOWS_DEVICES:
        stem = f"_{stem}"
    return f"{stem}{suffix.lower()}"


def accepted_suffixes() -> list[str]:
    """The file types the page takes."""
    return sorted(
        suffix
        for kind in ACCEPTED_KINDS
        for suffix in KIND_SUFFIXES[kind] - REFUSED_SUFFIXES
    )


def accepted_kind(name: str) -> str:
    """The kind of file `name` is. Raises ValidationError for one the page
    doesn't take."""
    path = Path(name)
    kind = kind_of(path)
    if kind not in ACCEPTED_KINDS or path.suffix in REFUSED_SUFFIXES:
        raise ValidationError(
            f"{name}: the page takes video, audio, images and PDFs, not this type."
        )
    return kind


def _is_media(path: Path, head: bytes) -> bool:
    with path.open("rb") as handle:
        content = handle.read(PLAYLIST_SEARCH_BYTES)
    if any(mark in content for mark in PLAYLIST_MARKS):
        return False
    if head.startswith(ID3_MARK):
        head = _after_id3(path, head)
    return (
        head.startswith(MEDIA_STARTS)
        or (head[:4] == b"RIFF" and head[8:12] in RIFF_TYPES)
        or head[4:8] in MP4_MARKS
        or _is_audio_frame(head)
    )


def _is_audio_frame(head: bytes) -> bool:
    """MP3 and AAC start with eleven set bits."""
    return len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0


def _after_id3(path: Path, head: bytes) -> bytes:
    """What follows the ID3 tag and its padding: FFmpeg skips the tag, then
    looks at the rest."""
    size = 0
    for byte in head[6:ID3_HEADER_BYTES]:  # seven bits a byte
        size = size << 7 | byte & 0x7F
    with path.open("rb") as handle:
        handle.seek(ID3_HEADER_BYTES + size)
        return handle.read(SIGNATURE_BYTES).lstrip(b"\0")


def check_content(path: Path, kind: str) -> None:
    """Refuse a file whose content isn't what its name says."""
    with path.open("rb") as handle:
        head = handle.read(SIGNATURE_BYTES)
    if kind == PDF:
        fits = PDF_MARK in head
    elif kind == IMAGE:
        fits = (
            head.startswith(IMAGE_STARTS)
            or (head[:4], head[8:12]) == WEBP_MARKS
            or (head[:3] == HEIF_START and head[4:8] == HEIF_MARK)
        )
    else:
        fits = _is_media(path, head)
    if not fits:
        wanted = "a PDF" if kind == PDF else f"{ARTICLES[kind]} Max can read"
        raise ValidationError(f"The content isn't {wanted}.")


def check_space(size: int) -> None:
    """Refuse `size` more bytes of uploads when they would fill the disk."""
    root = web_root()
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < size * SPACE_PER_BYTE + FREE_SPACE_LEFT:
        raise ValidationError("This computer's disk is too full for this file.")


def is_inside(path: Path, folder: Path) -> bool:
    """True for a path under `folder`, links followed."""
    resolved = path.resolve()
    return resolved != folder.resolve() and resolved.is_relative_to(folder.resolve())


def remove_job_folder(folder: Path) -> bool:
    """Delete one job's folder. False when some of it is left: on Windows a
    file still being sent or received can't be deleted."""
    if folder.parent != web_root() or not JOB_ID.fullmatch(folder.name):
        raise ValueError(f"Not a web job's folder: {folder}")
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def sweep(keep: frozenset[Path] = frozenset()) -> None:
    """Delete job folders older than KEEP_SECONDS, such as those a crash left."""
    root = web_root()
    if not root.is_dir():
        return
    for folder in root.iterdir():
        if folder in keep or folder.is_symlink() or not JOB_ID.fullmatch(folder.name):
            continue
        if folder.is_dir() and time.time() - folder.stat().st_mtime > KEEP_SECONDS:
            remove_job_folder(folder)
