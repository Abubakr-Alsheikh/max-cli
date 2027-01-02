"""Defaults shared by the CLI and the TUI (hardening Phase 4).

Both front ends import these values, so `max video compress --level max` and
the dashboard's "max" level produce the same file. The drift test in
`tests/interface/tui/test_preset_drift.py` checks that they stay in sync.
"""

from pathlib import Path
from typing import Optional

# --- video compress ---------------------------------------------------------
VIDEO_CRF_BY_LEVEL: dict[str, int] = {"high": 23, "balanced": 28, "max": 35}
DEFAULT_VIDEO_LEVEL = "balanced"
DEFAULT_VIDEO_PRESET = "medium"

# --- audio bitrates, keyed by the first letter of --quality -----------------
VIDEO_TO_AUDIO_BITRATES: dict[str, str] = {
    "s": "96k",
    "m": "128k",
    "h": "192k",
    "x": "320k",
}
DEFAULT_VIDEO_TO_AUDIO_QUALITY = "h"
AUDIO_CONVERT_BITRATES: dict[str, str] = {"s": "128k", "m": "192k", "h": "320k"}
DEFAULT_AUDIO_CONVERT_QUALITY = "h"
AUDIO_COMPRESS_BITRATES: dict[str, str] = {
    "s": "64k",
    "m": "96k",
    "h": "128k",
    "x": "192k",
}
DEFAULT_AUDIO_COMPRESS_QUALITY = "h"

# --- video color and denoise choices ----------------------------------------
COLOR_PRESETS = ("vivid", "vintage", "noir", "warm", "cool", "fade")
DENOISE_MODES = ("auto", "hiss", "hum", "speech")
DENOISE_STRENGTHS = ("mild", "medium", "aggressive")

# --- audio transcribe: what Gemini writes, and with which model --------------
TRANSCRIPT_FORMATS = ("txt", "srt")
DEFAULT_TRANSCRIPT_FORMAT = "txt"
# Used when GEMINI_MODEL is empty; the -latest alias follows Google's newest Flash.
DEFAULT_TRANSCRIBE_MODEL = "gemini-flash-latest"

# --- video cut-silence: what counts as a pause, and what of it stays ---------
SILENCE_THRESHOLD_DB = -30.0  # quieter than this is silence
SILENCE_MIN_SECONDS = 0.6  # pauses shorter than this stay
SILENCE_PADDING_SECONDS = 0.15  # kept at both ends of a cut, so words aren't clipped

# --- video concat: user-facing method -> MediaEngine.concatenate_videos -----
CONCAT_METHODS: dict[str, str] = {"fast": "concat", "safe": "filter"}
DEFAULT_CONCAT_METHOD = "fast"

# --- pdf --------------------------------------------------------------------
PDF_COMPRESS_DPI = 150
PDF_COMPRESS_QUALITY = 80
PDF_PASSWORD_LENGTH = 40  # the longest a PDF takes

# --- images and audio metadata ----------------------------------------------
STRIP_IMAGE_METADATA = True
# What `images convert --to` writes. Max reads more than this: every format
# Pillow opens, SVG (drawn by PyMuPDF) and HEIC with pillow-heif installed.
IMAGE_FORMATS = ("webp", "jpg", "png", "avif", "gif", "bmp", "tiff", "ico")
# What `max video convert --format` writes. A fixed list: the format becomes
# part of the output's path.
VIDEO_FORMATS = (
    "mp4",
    "mkv",
    "avi",
    "mov",
    "webm",
    "m4v",
    "flv",
    "wmv",
    "ts",
    "mpg",
    "3gp",
)
# Folder layouts for `max audio organize`, by tag: artist/, album/, genre/,
# artist/album/, or the album artist (falling back to the artist).
AUDIO_ORGANIZE_PATTERNS = (
    "artist",
    "album",
    "genre",
    "artist-album",
    "contributing-artists",
)
DEFAULT_AUDIO_ORGANIZE_PATTERN = "artist"
# The dashboard sorts into Artist/Album folders; the maintainer chose this to
# fix a real problem, so it deliberately differs from the CLI default.
TUI_AUDIO_ORGANIZE_PATTERN = "artist-album"


def crf_for_level(level: str) -> int:
    """CRF for a compress level name; unknown names get the balanced CRF."""
    return VIDEO_CRF_BY_LEVEL.get(
        level.lower(), VIDEO_CRF_BY_LEVEL[DEFAULT_VIDEO_LEVEL]
    )


def bitrate_for_quality(
    bitrates: dict[str, str], quality: str, default_quality: str
) -> str:
    """Look up a bitrate by the first letter of `quality` ("high" -> "h")."""
    key = quality.lower()[:1]
    return bitrates.get(key, bitrates[default_quality])


def sibling_path(
    input_path: Path, suffix: str = "", extension: Optional[str] = None
) -> Path:
    """`input_path`'s folder / stem + suffix + extension (default: same one).

    `sibling_path(Path("a/clip.mov"), "_compressed", "mp4")` is
    `a/clip_compressed.mp4`.
    """
    if extension is None:
        new_extension = input_path.suffix
    else:
        new_extension = f".{extension.lstrip('.')}"
    return input_path.parent / f"{input_path.stem}{suffix}{new_extension}"


# --- grab download: folders to sort downloads into ---------------------------
DOWNLOAD_SORT_NONE = "none"
DOWNLOAD_SORT_ALBUM = "album"
DOWNLOAD_SORT_ARTIST_ALBUM = "artist/album"
DOWNLOAD_SORT_CHOICES = (
    DOWNLOAD_SORT_NONE,
    DOWNLOAD_SORT_ALBUM,
    DOWNLOAD_SORT_ARTIST_ALBUM,
)
