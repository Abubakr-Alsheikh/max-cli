"""The page's jobs: uploaded files, one run at a time per job, and its results."""

import itertools
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Optional, Protocol

import max_cli
from max_cli.common.exceptions import ResourceNotFoundError, ValidationError
from max_cli.common.file_kinds import AUDIO, VIDEO
from max_cli.interface.web import forms, workspace
from max_cli.interface.web.process_tree import end_tree
from max_cli.interface.web.run_job import ALL_RESULTS_FILE, OUTCOME_FILE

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
        self._turns = itertools.count(1)
        self._quick = ThreadPoolExecutor(PARALLEL_JOBS, thread_name_prefix="web-job")
        self._slow = ThreadPoolExecutor(
            PARALLEL_SLOW_JOBS, thread_name_prefix="web-slow-job"
        )
        workspace.sweep()

    def create(self) -> Job:
        job = Job(workspace.new_job_folder())
        with self._lock:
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
        workspace.check_space(size)
        with self._lock:
            if job.next_file >= MAX_FILES:
                raise ValidationError(f"A job takes at most {MAX_FILES} files.")
            number = job.next_file
            job.next_file += 1
        folder = job.folder / str(number)
        folder.mkdir()
        path = folder / name
        try:
            _receive(source, size, path)
            workspace.check_content(path, kind)
        except (OSError, ValidationError):
            path.unlink(missing_ok=True)
            raise
        job.uploads[number] = Upload(path, kind, size)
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
        self._refuse_when_busy(job)
        _settle(job)  # a stopped run may still be ending
        with self._lock:
            self._refuse_when_busy(job)
            self._forget_results(job)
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
        workspace.remove_job_folder(job.folder)

    def remove_old(self) -> None:
        """Delete jobs nobody touched for a day."""
        oldest = time.monotonic() - workspace.KEEP_SECONDS
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            if job.touched < oldest and job.status not in BUSY:
                self.remove(job)
        with self._lock:
            keep = frozenset(job.folder for job in self._jobs.values())
        workspace.sweep(keep)

    def close(self) -> None:
        """Stop everything and delete the files: nothing can reach them once
        the server is gone."""
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            self.remove(job)
        self._quick.shutdown()
        self._slow.shutdown()

    def _refuse_when_busy(self, job: Job) -> None:
        if job.status in BUSY:
            raise ValidationError("This job is still working. Stop it first.")

    def _forget_results(self, job: Job) -> None:
        for result in job.results:
            try:
                result.path.unlink(missing_ok=True)
            except OSError as e:  # still being downloaded, on Windows
                logger.warning("Could not delete %s yet: %s", result.path, e)
        (job.folder / OUTCOME_FILE).unlink(missing_ok=True)
        job.results, job.messages, job.problems = [], [], []
        job.fields, job.notes = {}, []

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
            outcome = None if problem else _read_outcome(job.folder)
            if outcome is None:
                job.status = FAILED
                job.problems = [problem or "Max couldn't read this file: it crashed."]
                return
            job.messages, job.problems = outcome["messages"], outcome["problems"]
            job.fields, job.notes = outcome["fields"], outcome["notes"]
            job.results = _results(job.folder, outcome["files"])
            job.status = DONE if outcome["ok"] else FAILED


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


def _read_outcome(folder: Path) -> Optional[dict[str, Any]]:
    """What run_job wrote, or None when it ended before it could."""
    try:
        outcome: dict[str, Any] = json.loads(
            (folder / OUTCOME_FILE).read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return None
    return outcome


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
