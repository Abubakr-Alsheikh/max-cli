"""Shared FFmpeg plumbing for the video, audio and stream engines."""

import json
import logging
import re
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from max_cli.common.work_progress import current_listener
from max_cli.core.engines.ffmpeg_progress import follow

if TYPE_CHECKING:
    from max_cli.common.ffmpeg_resolver import ConfirmDownload, DownloadProgress

logger = logging.getLogger(__name__)

FFPROBE_TIMEOUT_SECONDS = 15
VERSION_PATTERN = re.compile(r"ffmpeg version n?(\d+)\.")
# The first FFmpeg that reads an option's value from a file as -/option.
FILE_OPTION_SINCE = 7
# File times can lag the clock by a timer tick (about 16 ms on Windows) or
# more on FAT; an output this much older than the run still counts as its own.
PARTIAL_SLACK_SECONDS = 2
# What _run's RuntimeError starts with; FFmpeg's own message follows.
FFMPEG_ERROR_PREFIX = "FFmpeg Error:"


class FFmpegEngine:
    """Resolves the FFmpeg binary and runs FFmpeg/ffprobe commands."""

    def __init__(
        self,
        auto_resolve: bool = True,
        confirm_download: Optional["ConfirmDownload"] = None,
        on_progress: Optional["DownloadProgress"] = None,
    ) -> None:
        self._confirm_download = confirm_download
        self._on_progress = on_progress
        self.ffmpeg_path: Path = self._resolve_ffmpeg(auto_resolve)

    def _resolve_ffmpeg(self, auto_resolve: bool) -> Path:
        system_path = shutil.which("ffmpeg")
        if system_path:
            return Path(system_path)

        from max_cli.common.ffmpeg_resolver import FFmpegResolver

        # Also where winget and Homebrew put it, before PATH knows.
        installed = FFmpegResolver().find_installed()
        if installed:
            return installed

        if auto_resolve:
            from max_cli.common.ffmpeg_resolver import resolve_ffmpeg

            return resolve_ffmpeg(
                auto_download=True,
                confirm_download=self._confirm_download,
                on_progress=self._on_progress,
            )

        raise RuntimeError(
            "FFmpeg is not installed or not in PATH. "
            "Install it via: 'brew install ffmpeg', 'sudo apt install ffmpeg', or Download from ffmpeg.org"
        )

    def _run(
        self,
        cmd: list[str],
        folder: Optional[Path] = None,
        *,
        part: tuple[int, int] = (1, 1),
        seconds: Optional[float] = None,
        joins: Optional[list[Path]] = None,
    ) -> None:
        """Run an FFmpeg command whose last word is the output file.

        A failed run (an error, or a cancelled queue task whose FFmpeg the
        worker ended) removes the half-written output: batches skip a file
        whose result exists, so a broken one would pass for finished work.

        `folder` is where FFmpeg runs, for filters that read or write a file:
        a plain name there needs none of the escaping a path in a filter does.
        The command's other paths must be absolute then.

        The rest is for the percentage: `part` (1, 2) is the first of two
        runs, `seconds` the result's length when it isn't the input's, and
        `joins` the files behind a list FFmpeg reads.
        """
        _refuse_own_input(cmd)
        started = time.time()
        try:
            with self._following(cmd, part, seconds, joins) as options:
                subprocess.run(
                    [cmd[0], *options, *cmd[1:]],
                    check=True,
                    capture_output=True,
                    cwd=folder,
                )
        except subprocess.CalledProcessError as e:
            _remove_partial(cmd[-1], started)
            error_msg = (e.stderr or b"").decode(errors="replace").strip()
            raise RuntimeError(f"{FFMPEG_ERROR_PREFIX} {error_msg}") from e

    @contextmanager
    def _following(
        self,
        cmd: list[str],
        part: tuple[int, int],
        seconds: Optional[float],
        joins: Optional[list[Path]],
    ) -> Iterator[list[str]]:
        """Options that make FFmpeg say how far it is, when someone listens
        and the result's length is known."""
        listener = current_listener()
        if listener is None:
            yield []
            return
        if seconds is None:
            seconds = self._length_of(joins or _inputs(cmd))
        if not seconds:
            yield []
            return
        with follow(listener, seconds, part) as options:
            yield options

    def _length_of(self, paths: list[Path]) -> float:
        """The files' lengths together; 0 when one is unknown."""
        lengths = [self._get_duration(path) for path in paths if path.is_file()]
        known = [length for length in lengths if length]
        return sum(known) if len(known) == len(paths) else 0.0

    def _major_version(self) -> Optional[int]:
        """FFmpeg's major version ("ffmpeg version 7.0.2" is 7); None for a
        build that names no number (git builds say "N-11234-g...")."""
        try:
            result = subprocess.run(
                [str(self.ffmpeg_path), "-version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=FFPROBE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("Could not read the FFmpeg version: %s", exc)
            return None
        match = VERSION_PATTERN.match(result.stdout or "")
        return int(match.group(1)) if match else None

    def _script_option(self, option: str) -> str:
        """The option that reads `option`'s value from a file: `-/option` on
        FFmpeg 7 and later, `-option_script` before (newer builds drop it)."""
        major = self._major_version()
        if major is not None and major < FILE_OPTION_SINCE:
            return f"-{option}_script"
        return f"-/{option}"

    def _ffprobe_path(self) -> Path:
        """ffprobe next to ffmpeg, else the one on PATH."""
        ffprobe_path = self.ffmpeg_path.with_name("ffprobe" + self.ffmpeg_path.suffix)
        if not ffprobe_path.is_file():
            ffprobe_path = Path(shutil.which("ffprobe") or ffprobe_path)
        return ffprobe_path

    def probe_media(self, input_path: Path) -> dict[str, Any]:
        """ffprobe's description of a file: its `format` and its `streams`.

        Raises RuntimeError when ffprobe can't run or can't read the file.
        """
        cmd = [
            str(self._ffprobe_path()),
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(input_path),
        ]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=FFPROBE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"ffprobe couldn't run: {exc}") from exc
        if result.returncode != 0:
            raise RuntimeError(
                (result.stderr or "ffprobe couldn't read the file").strip()
            )
        try:
            return json.loads(result.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError("ffprobe gave an answer Max couldn't read") from exc

    def _get_duration(self, input_path: Path) -> Optional[float]:
        """Media duration in seconds, or None when ffprobe cannot tell.

        Duration only drives progress reporting, so a missing ffprobe must not
        fail the operation; it is logged instead of silently returning 0.0.
        """
        cmd = [
            str(self._ffprobe_path()),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(input_path),
        ]
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=FFPROBE_TIMEOUT_SECONDS
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("Could not read duration of %s: %s", input_path, exc)
            return None
        if result.returncode != 0:
            logger.warning(
                "ffprobe could not read duration of %s: %s",
                input_path,
                (result.stderr or "").strip(),
            )
            return None
        try:
            return float(result.stdout.strip())
        except ValueError:
            logger.warning("ffprobe returned no numeric duration for %s", input_path)
            return None


def _inputs(cmd: list[str]) -> list[Path]:
    return [Path(value) for option, value in zip(cmd, cmd[1:-1]) if option == "-i"]


def _refuse_own_input(cmd: list[str]) -> None:
    """Refuse to write over a file the command reads. FFmpeg refuses too, but
    _remove_partial then took a file saved a moment ago for its half-written
    output, and deleted the original."""
    output = Path(cmd[-1]).absolute()
    for source in _inputs(cmd):
        if source.absolute() == output:
            raise RuntimeError(
                f"{FFMPEG_ERROR_PREFIX} {output.name} would replace itself."
                " Choose another format or output name."
            )


def _remove_partial(target: str, started: float) -> None:
    """Delete `target` when this run wrote it (changed since `started`).
    An older file is the user's or an earlier run's: FFmpeg failed before
    opening it, so it stays."""
    if not target or target.startswith("-"):
        return  # "-" is a pipe; an option means the command named no output
    path = Path(target)
    try:
        if path.is_file() and path.stat().st_mtime >= started - PARTIAL_SLACK_SECONDS:
            path.unlink()
    except OSError as exc:
        logger.warning("Could not remove the unfinished %s: %s", path, exc)
