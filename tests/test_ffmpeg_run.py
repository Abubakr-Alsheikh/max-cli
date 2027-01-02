"""FFmpegEngine._run: a failed run leaves no half-written output behind.

Batches skip a file whose result exists, so a broken result from a
cancelled or failed run would pass for finished work.
"""

import os
import subprocess
import time
from pathlib import Path

import pytest

from max_cli.core.engines.ffmpeg_base import FFmpegEngine


def _engine() -> FFmpegEngine:
    engine = FFmpegEngine.__new__(FFmpegEngine)
    engine.ffmpeg_path = Path("ffmpeg")
    return engine


def _fail_after_writing(target: Path):
    def run(cmd, **kwargs):
        target.write_bytes(b"half a video")
        raise subprocess.CalledProcessError(1, cmd, stderr=b"Killed")

    return run


def test_a_failed_run_removes_the_output_it_wrote(tmp_path, monkeypatch):
    output = tmp_path / "clip_compressed.mp4"
    monkeypatch.setattr(subprocess, "run", _fail_after_writing(output))

    with pytest.raises(RuntimeError, match="Killed"):
        _engine()._run(["ffmpeg", "-i", "clip.mp4", str(output)])

    assert not output.exists()


def test_a_failed_run_keeps_an_older_file(tmp_path, monkeypatch):
    """FFmpeg failed before it opened the output: the file is the user's."""
    output = tmp_path / "clip_compressed.mp4"
    output.write_bytes(b"earlier result")
    old = time.time() - 3600
    os.utime(output, (old, old))

    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr=b"No such file")

    monkeypatch.setattr(subprocess, "run", fail)

    with pytest.raises(RuntimeError):
        _engine()._run(["ffmpeg", "-i", "missing.mp4", str(output)])

    assert output.read_bytes() == b"earlier result"


def test_a_pipe_output_is_left_alone(monkeypatch):
    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr=None)

    monkeypatch.setattr(subprocess, "run", fail)

    with pytest.raises(RuntimeError, match="FFmpeg Error"):
        _engine()._run(["ffmpeg", "-i", "clip.mp4", "-f", "null", "-"])


def test_a_file_never_replaces_itself(tmp_path, monkeypatch):
    """`max video convert clip.mp4` names clip.mp4 as its output. FFmpeg
    refused, and the clean-up deleted the original when it was seconds old."""
    from max_cli.core.engines.video_engine import VideoEngine

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")

    def refuse(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr=b"same as Input #0")

    monkeypatch.setattr("subprocess.run", refuse)
    with pytest.raises(RuntimeError, match="replace itself"):
        VideoEngine().convert_format(clip, clip)
    assert clip.read_bytes() == b"video"


def test_stabilize_reads_the_motion_file_it_wrote(tmp_path, monkeypatch):
    """The first pass wrote FFmpeg's default transforms.trf into the current
    folder, and the second looked for another file by a path the filter
    couldn't read."""
    from max_cli.core.engines.video_engine import VideoEngine

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.chdir(tmp_path)
    Path("clip.mp4").write_bytes(b"video")
    passes = []

    def note(cmd, **kwargs):
        passes.append((cmd, kwargs["cwd"]))

    monkeypatch.setattr("subprocess.run", note)
    VideoEngine().stabilize_video(Path("clip.mp4"), Path("out.mp4"))

    (first, wrote_in), (second, read_in) = passes
    assert wrote_in == read_in and wrote_in != tmp_path
    assert "result=motion.trf" in first[first.index("-vf") + 1]
    assert "input=motion.trf:" in second[second.index("-vf") + 1]
    assert first[first.index("-i") + 1] == str(tmp_path / "clip.mp4")
    assert second[-1] == str(tmp_path / "out.mp4")
