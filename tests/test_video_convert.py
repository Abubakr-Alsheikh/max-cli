"""`max video convert`: the fixed list of formats, and the re-encode when the
streams can't be copied into the new container."""

import subprocess
from pathlib import Path

import pytest

from max_cli.common.exceptions import ValidationError
from max_cli.core.engines.video_engine import VideoEngine
from max_cli.core.operations import video


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    return VideoEngine()


def _fail_first(monkeypatch, stderr: bytes) -> list:
    """subprocess.run that fails once with `stderr`, then works."""
    commands: list = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        if len(commands) == 1:
            raise subprocess.CalledProcessError(1, cmd, stderr=stderr)

    monkeypatch.setattr("subprocess.run", run)
    return commands


@pytest.mark.parametrize(
    "suffix, codecs", [("mp4", ("libx264", "aac")), ("webm", ("libvpx-vp9", "libopus"))]
)
def test_streams_that_cannot_be_copied_are_encoded_again(
    engine, monkeypatch, tmp_path, suffix, codecs
):
    commands = _fail_first(monkeypatch, b"Could not find tag for codec")

    engine.convert_format(tmp_path / "a.mkv", tmp_path / f"b.{suffix}")

    assert len(commands) == 2
    again = commands[1]
    assert again[again.index("-c:v") + 1] == codecs[0]
    assert again[again.index("-c:a") + 1] == codecs[1]


def test_a_stopped_conversion_does_not_start_again(engine, monkeypatch, tmp_path):
    commands = _fail_first(monkeypatch, b"")  # ended by a cancel: no message

    with pytest.raises(RuntimeError):
        engine.convert_format(tmp_path / "a.mkv", tmp_path / "b.mp4")

    assert len(commands) == 1


@pytest.mark.parametrize("bad", ["../../evil", "/etc/x", "exe", ""])
def test_a_format_outside_the_list_is_refused(dummy_video: Path, bad):
    with pytest.raises(ValidationError, match="Unknown format"):
        video.convert(dummy_video, format=bad, engine=object())
