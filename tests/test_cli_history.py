"""`max history`: the activity log in the terminal."""

from typer.testing import CliRunner

from max_cli.common.activity_log import ActivityLog
from max_cli.interface.cli_history import app

runner = CliRunner()


def _log() -> None:
    log = ActivityLog()
    log.add_entry("video", "compress", "success", {"message": "Saved a.mp4"}, 3200)
    log.add_entry("pdf", "merge", "failed", {"error": "damaged [red] file"})
    log.add_entry("grab", "download", "success", {"message": "Saved song.mp3"})


def test_it_lists_every_kind_newest_first():
    _log()
    output = runner.invoke(app, []).output
    assert output.index("song.mp3") < output.index("damaged [red]")
    assert "3.2s" in output and "video compress" in output


def test_it_narrows_by_kind_failure_and_text():
    _log()
    assert "song.mp3" in (only := runner.invoke(app, ["-k", "grab"]).output)
    assert "a.mp4" not in only
    assert "a.mp4" not in (failed := runner.invoke(app, ["--failed"]).output)
    assert "damaged" in failed
    assert "damaged" not in (found := runner.invoke(app, ["-s", "A.MP4"]).output)
    assert "a.mp4" in found


def test_it_says_how_many_it_left_out():
    _log()
    assert "2 more" in runner.invoke(app, ["-n", "1"]).output


def test_an_unknown_kind_exits_1():
    result = runner.invoke(app, ["-k", "music"])
    assert result.exit_code == 1 and "download" in result.output


def test_nothing_logged_yet():
    assert "Nothing to show" in runner.invoke(app, []).output
