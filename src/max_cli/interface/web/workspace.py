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
from max_cli.common.file_kinds import IMAGE, KIND_SUFFIXES, PDF, kind_of

logger = logging.getLogger(__name__)

KEEP_SECONDS = 24 * 60 * 60
JOB_ID_BYTES = 16
JOB_ID = re.compile(r"[A-Za-z0-9_-]{22}")
MAX_STEM_CHARS = 100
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
ACCEPTED_KINDS = (IMAGE, PDF)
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
HEIF_MARK = b"ftyp"  # AVIF and HEIC, at byte 4
PDF_MARK = b"%PDF-"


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
    stem = kept[: len(kept) - len(suffix)].strip(" .")[:MAX_STEM_CHARS] or "file"
    if stem.split(".")[0].strip().lower() in WINDOWS_DEVICES:
        stem = f"_{stem}"
    return f"{stem}{suffix.lower()}"


def accepted_suffixes() -> list[str]:
    """What the page's file chooser offers."""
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
        raise ValidationError(f"{name}: the page takes images and PDFs, not this type.")
    return kind


def check_content(path: Path, kind: str) -> None:
    """Refuse a file whose content isn't what its name says."""
    with path.open("rb") as handle:
        head = handle.read(SIGNATURE_BYTES)
    if kind == PDF:
        fits = PDF_MARK in head
    else:
        fits = (
            head.startswith(IMAGE_STARTS)
            or (head[:4], head[8:12]) == WEBP_MARKS
            or head[4:8] == HEIF_MARK
        )
    if not fits:
        wanted = "a PDF" if kind == PDF else "an image Max can read"
        raise ValidationError(f"The content isn't {wanted}.")


def check_space(size: int) -> None:
    """Refuse an upload that would fill the disk."""
    root = web_root()
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < size * SPACE_PER_BYTE + FREE_SPACE_LEFT:
        raise ValidationError("This computer's disk is too full for this file.")


def is_inside(path: Path, folder: Path) -> bool:
    """True for a path under `folder`, links followed."""
    resolved = path.resolve()
    return resolved != folder.resolve() and resolved.is_relative_to(folder.resolve())


def remove_job_folder(folder: Path) -> None:
    """Delete one job's folder. A file still being downloaded stays locked on
    Windows; the sweep gets it later."""
    if folder.parent != web_root() or not JOB_ID.fullmatch(folder.name):
        raise ValueError(f"Not a web job's folder: {folder}")
    shutil.rmtree(folder, ignore_errors=True)
    if folder.exists():
        logger.warning("Could not delete all of %s yet", folder)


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
