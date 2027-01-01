"""The page's jobs: uploaded files, one run at a time per job, and its results."""

import itertools
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Optional, Protocol

import max_cli
from max_cli.common.exceptions import MaxError, ResourceNotFoundError, ValidationError
from max_cli.common.file_kinds import AUDIO, VIDEO
from max_cli.interface.web import forms, workspace
from max_cli.interface.web.process_tree import end_tree
from max_cli.interface.web.run_job import (
    ALL_RESULTS_FILE,
    OUTCOME_FILE,
    PROGRESS_FILE,
)

logger = logging.getLogger(__name__)

RUN_JOB_COMMAND = ("-m", "max_cli.interface.web.run_job")
# The process starts here and not in the user's folder: `python -m` imports
# from its working folder first, and a json.py in Downloads would run.
IMPORT_ROOT = Path(max_cli.__file__).resolve().parent.parent
ERROR_LOG = "errors.log"
PARALLEL_JOBS = 2
# Video, audio and OCR wait in a line of their own: one FFmpeg uses the whole
# processor, and a photo shouldn't wait behind an hour of video.
PARALLEL_SLOW_JOBS = 1
SLOW_KINDS = frozenset({VIDEO, AUDIO})
RUN_TIMEOUT_SECONDS = 30 * 60  # for the quick ones; a long video may take hours
MAX_FILES = 100
MAX_JOBS = 200  # a page makes one for each set of files
IDLE_SECONDS = 60 * 60  # a job untouched for this long may go to make room
FILES_FREE_SECONDS = 3  # how long a closed connection may hold its file
CHUNK_BYTES = 1024 * 1024

READY = "ready"  # files can be added, an action can start
WAITING = "waiting"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
STOPPED = "stopped"
BUSY = frozenset({WAITING, RUNNING})


class Readable(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...


@dataclass
class Upload:
    path: Path
    kind: str
    size: int


@dataclass
class Result:
    path: Path
    size: int
    source_size: Optional[int] = None


@dataclass
class Job:
    folder: Path
    uploads: dict[int, Upload] = field(default_factory=dict)
    next_file: int = 0
    receiving: int = 0  # uploads on their way
    starting: threading.Lock = field(default_factory=threading.Lock)
    status: str = READY
    action: str = ""
    slow: bool = False
    turn: int = 0  # its place in the line: lower goes first
    results: list[Result] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    process: Optional["subprocess.Popen[bytes]"] = None
    future: Optional["Future[None]"] = None
    touched: float = field(default_factory=time.monotonic)

    @property
    def id(self) -> str:
        return self.folder.name

    def to_dict(self) -> dict[str, Any]:
        """What the page sees: names and sizes, never a path."""
        return {
            "id": self.id,
            "status": self.status,
            "progress": _read(self.folder / PROGRESS_FILE)
            if self.status == RUNNING
            else None,
            "action": self.action,
            "files": [
                {
                    "number": number,
                    "name": upload.path.name,
                    "kind": upload.kind,
                    "size": upload.size,
                }
                for number, upload in sorted(self.uploads.items())
            ],
            "messages": self.messages,
            "problems": self.problems,
            "fields": self.fields,
            "notes": self.notes,
            "results": [
                {
                    "name": result.path.name,
                    "size": result.size,
                    "source_size": result.source_size,
                    "all": result.path.name == ALL_RESULTS_FILE,
                }
                for result in self.results
            ],
        }


class Jobs:
    """Every job of one running server. Safe to call from many threads."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._incoming = 0  # bytes of uploads on their way
        self._leftovers: set[Path] = set()  # folders of removed jobs
        self._turns = itertools.count(1)
        self._quick = ThreadPoolExecutor(PARALLEL_JOBS, thread_name_prefix="web-job")
        self._slow = ThreadPoolExecutor(
            PARALLEL_SLOW_JOBS, thread_name_prefix="web-slow-job"
        )
        workspace.sweep()

    def create(self) -> Job:
        with self._lock:
            crowded = len(self._jobs) >= MAX_JOBS
        if crowded:
            self._remove_untouched(IDLE_SECONDS)
        with self._lock:
            if len(self._jobs) >= MAX_JOBS:
                raise ValidationError(
                    "Max has too many jobs open. Press Start over on another page."
                )
            job = Job(workspace.new_job_folder())
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise ResourceNotFoundError("This job is gone. Add the files again.")
        job.touched = time.monotonic()
        return job

    def ahead(self, job: Job) -> int:
        """How many jobs run or wait before this one."""
        if job.status != WAITING:
            return 0
        with self._lock:
            return sum(
                other.status in BUSY
                and other.slow == job.slow
                and other.turn < job.turn
                for other in self._jobs.values()
            )

    def add_file(self, job: Job, name: str, size: int, source: Readable) -> int:
        """Store `size` bytes from `source` as a new file; its number."""
        name = workspace.clean_name(name)
        kind = workspace.accepted_kind(name)
        with self._lock:
            if len(job.uploads) + job.receiving >= MAX_FILES:
                raise ValidationError(f"A job takes at most {MAX_FILES} files.")
            workspace.check_space(size + self._incoming)
            number = job.next_file
            job.next_file += 1
            job.receiving += 1
            self._incoming += size
        folder = job.folder / str(number)
        path = folder / name
        try:
            folder.mkdir()
            _receive(source, size, path)
            self._refuse_when_gone(job)
            workspace.check_content(path, kind)
            with self._lock:
                self._refuse_when_gone(job)
                job.uploads[number] = Upload(path, kind, size)
        except (OSError, MaxError):
            path.unlink(missing_ok=True)
            self.clean_leftovers()
            raise
        finally:
            with self._lock:
                job.receiving -= 1
                self._incoming -= size
        job.touched = time.monotonic()
        return number

    def remove_file(self, job: Job, number: int) -> None:
        with self._lock:
            self._refuse_when_busy(job)
            upload = job.uploads.pop(number, None)
        if upload is None:
            raise ResourceNotFoundError("This file is gone already.")
        upload.path.unlink(missing_ok=True)

    def start(
        self,
        job: Job,
        action_id: str,
        values: Mapping[str, Any],
        file_numbers: list[int],
    ) -> None:
        action = forms.web_action(action_id)
        try:
            files = [job.uploads[number].path for number in file_numbers]
        except KeyError:
            raise ValidationError("A chosen file isn't uploaded.") from None
        runs = forms.runs_for(action, values, files)
        slow = action.queueable or any(
            job.uploads[number].kind in SLOW_KINDS for number in file_numbers
        )
        if slow and action.group != "pdf":
            _require_ffmpeg()
        with job.starting:  # a second request must not settle the first's run
            self._refuse_when_busy(job)
            _settle(job)  # a stopped run may still be ending
            _forget_results(job)
            with self._lock:
                job.status, job.action, job.slow = WAITING, action_id, slow
                job.turn = next(self._turns)
                pool = self._slow if slow else self._quick
                job.future = pool.submit(self._run, job, action_id, runs)

    def stop(self, job: Job) -> None:
        """End the job's process. Its files stay, to try again."""
        with self._lock:
            if job.status not in BUSY:
                return
            job.status = STOPPED
            if job.process is not None:
                end_tree(job.process.pid)

    def remove(self, job: Job) -> None:
        self.stop(job)
        _settle(job)
        with self._lock:
            self._jobs.pop(job.id, None)
            self._leftovers.add(job.folder)
        self.clean_leftovers()

    def clean_leftovers(self) -> bool:
        """Delete the folders of removed jobs. False when a file in one is
        still being sent or received: the end of that calls this again."""
        with self._lock:
            self._leftovers = {
                folder
                for folder in self._leftovers
                if not workspace.remove_job_folder(folder)
            }
            return not self._leftovers

    def remove_old(self) -> None:
        """Delete jobs nobody touched for a day."""
        self._remove_untouched(workspace.KEEP_SECONDS)
        with self._lock:
            keep = frozenset(job.folder for job in self._jobs.values())
        workspace.sweep(keep)

    def _remove_untouched(self, seconds: float) -> None:
        oldest = time.monotonic() - seconds
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            if job.touched < oldest and job.status not in BUSY and not job.receiving:
                self.remove(job)

    def close(self) -> None:
        """Stop everything and delete the files: nothing can reach them once
        the server is gone. It closed its connections, which lets go of the
        files being sent a moment later."""
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            self.remove(job)
        if not _in_time(self.clean_leftovers):
            logger.warning("Could not delete %s", self._leftovers)
        self._quick.shutdown()
        self._slow.shutdown()

    def _refuse_when_gone(self, job: Job) -> None:
        """Start over deletes a job while its files are still coming in."""
        with self._lock:
            if job.id not in self._jobs:
                raise ResourceNotFoundError("This job is gone.")

    def _refuse_when_busy(self, job: Job) -> None:
        if job.status in BUSY:
            raise ValidationError("This job is still working. Stop it first.")

    def _run(self, job: Job, action_id: str, runs: list[dict[str, Any]]) -> None:
        request = json.dumps(
            {
                "folder": str(job.folder),
                "action": action_id,
                "runs": runs,
                "slow": job.slow,
                "server": os.getpid(),
            }
        ).encode("utf-8")
        try:
            (job.folder / PROGRESS_FILE).unlink(missing_ok=True)  # the last run's
            with (job.folder / ERROR_LOG).open("wb") as errors:
                with self._lock:
                    if job.status != WAITING:
                        return
                    process = _start_process(errors)
                    job.process = process
                    job.status = RUNNING
                problem = _wait(
                    process, request, None if job.slow else RUN_TIMEOUT_SECONDS
                )
        except OSError as e:
            logger.warning("Could not run %s: %s", action_id, e)
            problem = "Max couldn't start the work."
        self._finish(job, problem)

    def _finish(self, job: Job, problem: str) -> None:
        with self._lock:
            job.process = None
            if job.status == STOPPED:
                return
            outcome = None if problem else _read(job.folder / OUTCOME_FILE)
            if outcome is None:
                job.status = FAILED
                job.problems = [problem or "Max couldn't read this file: it crashed."]
                return
            job.messages, job.problems = outcome["messages"], outcome["problems"]
            job.fields, job.notes = outcome["fields"], outcome["notes"]
            job.results = _results(job.folder, outcome["files"])
            job.status = DONE if outcome["ok"] else FAILED


def _in_time(work: Callable[[], bool]) -> bool:
    """Try `work` until it says True, for FILES_FREE_SECONDS."""
    ends = time.monotonic() + FILES_FREE_SECONDS
    while not work():
        if time.monotonic() > ends:
            return False
        time.sleep(0.1)
    return True


def _forget_results(job: Job) -> None:
    """Delete the last run's results. Windows keeps a file that's being
    downloaded, and writing over it would break that download."""

    def delete() -> bool:
        try:
            for result in job.results:
                result.path.unlink(missing_ok=True)
        except OSError:
            return False
        return True

    if not _in_time(delete):
        raise ValidationError("A result is still downloading. Try again after it.")
    (job.folder / OUTCOME_FILE).unlink(missing_ok=True)
    job.results, job.messages, job.problems = [], [], []
    job.fields, job.notes = {}, []


def _settle(job: Job) -> None:
    """Wait for the job's last run to end, or take it out of the line."""
    if job.future is not None and not job.future.cancel():
        job.future.result()


def _start_process(errors: IO[bytes]) -> "subprocess.Popen[bytes]":
    # CREATE_NO_WINDOW exists only on Windows, where a console would flash up.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(  # noqa: S603 - our own interpreter and module, no shell
        [sys.executable, *RUN_JOB_COMMAND],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=errors,
        cwd=IMPORT_ROOT,
        creationflags=flags,
    )


def _require_ffmpeg() -> None:
    from max_cli.core.engines.ffmpeg_base import FFmpegEngine

    try:
        FFmpegEngine(auto_resolve=False)
    except RuntimeError:
        raise ValidationError(
            "Video and audio need FFmpeg, which this computer doesn't have."
            " Run max config setup-ffmpeg on it, then try again."
        ) from None


def _wait(
    process: "subprocess.Popen[bytes]", request: bytes, timeout: Optional[int]
) -> str:
    """Send the request and wait for the work. What went wrong, or ""."""
    try:
        process.communicate(request, timeout=timeout)
    except subprocess.TimeoutExpired:
        end_tree(process.pid)
        process.wait()
        return "This took too long, so Max stopped it."
    return ""


def _receive(source: Readable, size: int, path: Path) -> None:
    """Stream the upload to disk, so its size never sits in memory."""
    left = size
    with path.open("xb") as target:
        while left:
            chunk = source.read(min(left, CHUNK_BYTES))
            if not chunk:
                raise ConnectionError("The upload stopped before the end.")
            target.write(chunk)
            left -= len(chunk)


def _read(path: Path) -> Optional[dict[str, Any]]:
    """What run_job wrote, or None when it hasn't or couldn't."""
    try:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data


def _results(folder: Path, files: list[dict[str, Any]]) -> list[Result]:
    """The results to offer: files that exist inside the job's folder."""
    results = []
    for item in files:
        path = Path(item["path"])
        if path.is_file() and workspace.is_inside(path, folder):
            results.append(Result(path, path.stat().st_size, item["source_size"]))
        else:
            logger.warning("Left out a result outside the job's folder: %s", path)
    archive = folder / ALL_RESULTS_FILE
    if len(results) > 1 and archive.is_file():
        results.append(Result(archive, archive.stat().st_size))
    return results
