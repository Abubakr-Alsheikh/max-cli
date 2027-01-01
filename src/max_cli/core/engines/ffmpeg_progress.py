"""How far a running FFmpeg has come: it writes its position in the result to
a file (`-progress`), and a thread reads it while `subprocess.run` waits."""

import re
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from max_cli.common.work_progress import Listener

LOOK_EVERY_SECONDS = 0.5
TAIL_BYTES = 2048  # a few of FFmpeg's reports, which grow the file
POSITION = re.compile(rb"^out_time_us=(\d+)", re.MULTILINE)
MICROSECONDS = 1_000_000


def position(report_file: Path) -> Optional[float]:
    """Seconds of the result written so far; None before the first report."""
    try:
        with report_file.open("rb") as report:
            report.seek(0, 2)
            report.seek(max(0, report.tell() - TAIL_BYTES))
            found = POSITION.findall(report.read())
    except OSError:
        return None  # FFmpeg hasn't made it yet
    return int(found[-1]) / MICROSECONDS if found else None


@contextmanager
def follow(
    listener: Listener, seconds: float, part: tuple[int, int] = (1, 1)
) -> Iterator[list[str]]:
    """The options to give FFmpeg; `listener` hears of its progress inside the
    `with`. `seconds` is the result's length. `part` (2, 2) is the second of
    two runs: it goes from a half to the whole."""
    number, parts = part
    ended = threading.Event()

    def watch(report_file: Path) -> None:
        while not ended.wait(LOOK_EVERY_SECONDS):
            done = position(report_file)
            if done is not None:
                listener((number - 1 + min(done / seconds, 1.0)) / parts)

    with tempfile.TemporaryDirectory(prefix="max-progress-") as folder:
        report_file = Path(folder) / "progress.txt"
        watcher = threading.Thread(target=watch, args=(report_file,), daemon=True)
        watcher.start()
        try:
            yield ["-progress", str(report_file)]
        finally:
            ended.set()
            watcher.join()
