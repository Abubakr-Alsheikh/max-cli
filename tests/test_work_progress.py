"""How far FFmpeg and OCR are, for the queue and the web page."""

import subprocess
import time
from pathlib import Path

import pytest

from max_cli.common.work_progress import current_listener, listen, report
from max_cli.core.engines import ffmpeg_progress
from max_cli.core.engines.ffmpeg_base import FFmpegEngine
from max_cli.core.engines.media_engine import MediaEngine


@pytest.fixture
def engine(monkeypatch) -> MediaEngine:
    monkeypatch.setattr(ffmpeg_progress, "LOOK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(FFmpegEngine, "_get_duration", lambda self, path: 10.0)
    engine = MediaEngine.__new__(MediaEngine)
    engine.ffmpeg_path = Path("ffmpeg")
    return engine


@pytest.fixture
def commands(monkeypatch) -> list:
    """FFmpeg's runs: each gets to the fifth second, then ends."""
    seen = []

    def run(cmd, **kwargs):
        seen.append(cmd)
        if "-progress" in cmd:
            report_file = Path(cmd[cmd.index("-progress") + 1])
            report_file.write_text(
                "out_time_us=N/A\nprogress=continue\n"
                "out_time_us=2000000\nout_time_us=5000000\n",
                encoding="utf-8",
            )
            time.sleep(0.2)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    return seen


@pytest.fixture
def clip(tmp_path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"video")
    return path


def test_nobody_listening_changes_nothing(engine, commands, clip, tmp_path):
    engine.compress_video(clip, tmp_path / "out.mp4")

    assert "-progress" not in commands[0]
    report(0.5)  # no listener: no error either


def test_a_listener_hears_how_far_ffmpeg_is(engine, commands, clip, tmp_path):
    heard = []
    with listen(heard.append):
        engine.compress_video(clip, tmp_path / "out.mp4")

    assert set(heard) == {0.5}
    assert current_listener() is None


def test_two_passes_make_one_percentage(engine, commands, clip, tmp_path):
    heard = []
    with listen(heard.append):
        engine.compress_to_bitrate(clip, tmp_path / "out.mp4", 500, 64)

    assert sorted(set(heard)) == [0.25, 0.75]


@pytest.mark.parametrize(
    "start, end, duration, share",
    [
        ("0", "0:08", None, 0.625),
        ("2", None, None, 0.625),
        ("0", None, "20", 0.5),  # the video is shorter than that
    ],
)
def test_a_cut_counts_its_own_length(
    engine, commands, clip, tmp_path, start, end, duration, share
):
    heard = []
    with listen(heard.append):
        engine.trim_video(clip, tmp_path / "out.mp4", start, end, duration)

    assert set(heard) == {share}


def test_a_cut_ffmpeg_alone_understands_has_no_percentage(
    engine, commands, clip, tmp_path
):
    heard = []
    with listen(heard.append):
        engine.trim_video(clip, tmp_path / "out.mp4", "1500ms")

    assert heard == [] and len(commands) == 1


def test_joined_videos_count_together(engine, commands, clip, tmp_path):
    heard = []
    with listen(heard.append):
        engine.concatenate_videos([clip, clip], tmp_path / "out.mp4")

    assert set(heard) == {0.25}


def test_an_unknown_length_runs_without_a_percentage(
    engine, commands, clip, tmp_path, monkeypatch
):
    monkeypatch.setattr(FFmpegEngine, "_get_duration", lambda self, path: None)
    heard = []
    with listen(heard.append):
        engine.compress_video(clip, tmp_path / "out.mp4")

    assert heard == [] and "-progress" not in commands[0]


def test_a_queued_action_shows_its_percentage(monkeypatch, clip):
    from max_cli.core.catalog import runner
    from max_cli.core.engines.task_queue import TaskItem, TaskType
    from max_cli.core.operations.result import ActionResult

    def work(action, args, **hooks):
        report(0.421)
        return ActionResult(True, "Done")

    monkeypatch.setattr(runner, "run_action", work)
    task = TaskItem(
        type=TaskType.ACTION,
        title="Compress",
        payload={"action": "video.compress", "args": {"target": str(clip)}},
    )

    runner._action_executor(task)

    assert task.progress == 42.1
