"""One web job's work, in a process of its own (`jobs.py` starts it).

A damaged file that crashes a parser ends this process and not the server,
and Stop can end it at any moment. The request comes on stdin, so a password
never shows in the process list. The outcome goes to a file in the job's
folder, because PDF libraries print to stdout.
"""

import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Optional

from max_cli.common.atomic import atomic_write_json
from max_cli.common.work_progress import listen
from max_cli.core.catalog import get_action
from max_cli.core.catalog.activity import record
from max_cli.core.catalog.runner import coerce_args, run_action
from max_cli.core.catalog.spec import Action
from max_cli.core.engines.background_worker import lower_priority
from max_cli.core.operations.result import ActionResult
from max_cli.interface.web.process_tree import end_tree

logger = logging.getLogger(__name__)

OUTCOME_FILE = "outcome.json"
PROGRESS_FILE = "progress.json"
FILE_CONTENTS = ("fields", "tags", "stream")  # details the page shows
FORM_VALUES = "field"  # pdf form-fill
ALL_RESULTS_FILE = "max-results.zip"
# Above this the ZIP, a second copy of each result, costs too much disk.
MAX_ZIP_BYTES = 1_000_000_000


def without_folder(text: str, folder: Path) -> str:
    """`text` with paths in the job's folder cut down to the file's name."""
    # Some libraries quote a path, which doubles its backslashes.
    parts = [re.escape(part) for part in re.split(r"[\\/]+", str(folder))]
    inside = r"[\\/]+".join(parts)
    return re.sub(inside + r"(?:[\\/]+\d+(?=[\\/]|$))?[\\/]*", "", text)


def _run_one(action: Action, raw_args: dict[str, Any]) -> tuple[ActionResult, str]:
    """The result, and the error that stopped the run (or "")."""
    started = time.monotonic()
    args = coerce_args(action, raw_args)
    result: Optional[ActionResult] = None
    error = ""
    try:
        result = run_action(action, raw_args)
    except Exception as e:  # the edge of this process: the page shows the text
        logger.exception("%s failed", action.id)
        error = str(e) or type(e).__name__
    # What a form holds stays out of the log: the job's copies are deleted.
    logged = result and replace(
        result,
        details={
            name: value
            for name, value in result.details.items()
            if name not in FILE_CONTENTS
        },
    )
    record(
        action,
        {name: value for name, value in args.items() if name != FORM_VALUES},
        logged,
        error=error,
        seconds=time.monotonic() - started,
        via="web",
    )
    if result is None:
        return ActionResult(False, error), error
    return result, "" if result.ok else result.message


def _tell_progress(folder: Path, number: int, count: int, share: float) -> None:
    """Which run this is and how far it is, for the page."""
    try:
        atomic_write_json(
            folder / PROGRESS_FILE, {"run": number, "runs": count, "share": share}
        )
    except OSError as e:  # Windows: the server is reading the last one
        logger.debug("Skipped a progress report: %s", e)


def _zip_folder(folder: Path) -> Path:
    """A folder of results (pdf rip) as one file to download."""
    archive = folder.with_name(f"{folder.name}.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as target:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                target.write(path, path.relative_to(folder))
    shutil.rmtree(folder)
    return archive


def _zip_all(files: list[Path], archive: Path) -> None:
    used: set[str] = set()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as target:
        for path in files:
            name, number = path.name, 2
            while name.lower() in used:
                name = f"{path.stem} ({number}){path.suffix}"
                number += 1
            used.add(name.lower())
            target.write(path, name)


def _failures(result: ActionResult) -> list[str]:
    return [
        f"{item.get('file', '')}: {item.get('error', '')}"
        for item in result.details.get("failed", [])
    ]


def run(folder: Path, action_id: str, runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Run them in order. One that fails doesn't stop the rest."""
    action = get_action(action_id)
    files: list[Path] = []
    sizes: list[Optional[int]] = []
    problems: list[str] = []
    messages: list[str] = []
    fields: dict[str, str] = {}
    notes: list[str] = []
    for number, raw_args in enumerate(runs, 1):
        tell = partial(_tell_progress, folder, number, len(runs))
        tell(0.0)
        with listen(tell):
            result, error = _run_one(action, raw_args)
        target = raw_args.get("target")
        if isinstance(target, list) and len(target) == 1:
            (target,) = target  # an image: the action takes several elsewhere
        source = Path(target) if isinstance(target, str) else None
        name = source.name if source else ""
        failures = _failures(result)
        if error and not failures:
            failures = [f"{name}: {error}" if len(runs) > 1 and name else error]
        problems += failures
        if not result.ok:
            continue
        outputs = [
            _zip_folder(path) if path.is_dir() else path for path in result.output_files
        ]
        files += outputs
        # One file made from one file: the page says how much smaller it is.
        size = source.stat().st_size if source and len(outputs) == 1 else None
        sizes += [size for _ in outputs]
        messages.append(result.message)
        owner = f"{name}: " if len(runs) > 1 and name else ""
        fields.update(
            {
                f"{owner}{key}": str(value)
                for part in FILE_CONTENTS
                for key, value in (result.details.get(part) or {}).items()
                if value not in (None, "")
            }
        )
        if result.details.get("over_size"):
            notes.append(f"{name or 'A result'} is still over the size you asked for.")
        notes += [
            f"{still} moves, but this format holds one picture: Max kept the first."
            for still in result.details.get("stills") or []
        ]
        notes += [str(note) for note in result.details.get("differences") or []]
    if len(files) > 1 and sum(path.stat().st_size for path in files) < MAX_ZIP_BYTES:
        _zip_all(files, folder / ALL_RESULTS_FILE)
    return {
        "ok": bool(messages),
        "messages": [without_folder(text, folder) for text in messages],
        "problems": [without_folder(text, folder) for text in problems],
        "files": [
            {"path": str(path), "source_size": size} for path, size in zip(files, sizes)
        ],
        "fields": fields,
        "notes": notes,
    }


def _end_with(server_pid: int) -> None:
    """End this process and the FFmpeg it started when the server is gone:
    closing the terminal ends the server without a word to its jobs."""
    import psutil

    try:
        psutil.Process(server_pid).wait()
    except psutil.Error:
        logger.info("The server had ended already")
    end_tree(os.getpid())


def main() -> None:
    logging.basicConfig(stream=sys.stderr)
    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    threading.Thread(target=_end_with, args=(request["server"],), daemon=True).start()
    if request["slow"]:
        lower_priority()
    folder = Path(request["folder"])
    outcome = run(folder, request["action"], request["runs"])
    atomic_write_json(folder / OUTCOME_FILE, outcome)


if __name__ == "__main__":
    main()
