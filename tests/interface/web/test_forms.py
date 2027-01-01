"""The catalog as web forms: what the page offers, and what it refuses."""

from pathlib import Path

import pytest

from max_cli.common.exceptions import ValidationError
from max_cli.core.catalog import actions_for, group_names
from max_cli.core.catalog.spec import PATH_KINDS, Danger, Surface
from max_cli.interface.web import forms

# Dashboard actions the page leaves out, and why.
NOT_ON_THE_PAGE = {
    "video.concat": "reads its videos from a pattern or a list of paths",
    "audio.denoise": "video.denoise takes audio files too",
    "audio.transcribe": "spends the owner's Gemini key",
    "audio.set": "changes the file in place",
    "audio.clear": "changes the file in place",
    "audio.batch": "changes the files in place",
    "audio.organize": "moves files",
}
WHOLE_GROUPS_LEFT_OUT = {
    "files": "works on the folders of this computer",
    "grab": "downloads to this computer",
    "tools": "uses this computer's clipboard",
}


def test_each_dashboard_action_is_offered_or_left_out_for_a_reason():
    missing = [
        action.id
        for group in group_names()
        if group not in WHOLE_GROUPS_LEFT_OUT
        for action in actions_for(group, Surface.DASHBOARD)
        if Surface.WEB not in action.surfaces and action.id not in NOT_ON_THE_PAGE
    ]
    assert missing == []


def test_left_out_groups_stay_out():
    for group in WHOLE_GROUPS_LEFT_OUT:
        assert actions_for(group, Surface.WEB) == ()


def test_nothing_on_the_page_moves_overwrites_or_deletes():
    for action in forms.web_actions():
        assert action.danger in (Danger.NONE, Danger.WRITES_NEW), action.id


def test_each_action_takes_files_of_a_known_kind_and_shows_no_path():
    for action in forms.web_actions():
        described = forms.describe(action)
        assert described["kinds"], action.id
        shown = {field["name"] for field in described["fields"]}
        paths = {param.name for param in action.params if param.kind in PATH_KINDS}
        assert not shown & (paths | {"workers"}), action.id


def test_one_run_per_file():
    action = forms.web_action("images.resize")
    runs = forms.runs_for(action, {"width": "50"}, [Path("a.png"), Path("b.jpg")])
    assert runs == [
        {"width": "50", "target": ["a.png"]},
        {"width": "50", "target": ["b.jpg"]},
    ]


def test_a_list_action_keeps_the_order():
    action = forms.web_action("pdf.merge")
    (run,) = forms.runs_for(action, {}, [Path("b.pdf"), Path("a.pdf")])
    assert run == {"inputs": ["b.pdf", "a.pdf"]}


def test_compare_needs_two_files():
    action = forms.web_action("pdf.compare")
    (run,) = forms.runs_for(action, {}, [Path("a.pdf"), Path("b.pdf")])
    assert run == {"file1": "a.pdf", "file2": "b.pdf"}
    with pytest.raises(ValidationError, match="exactly 2"):
        forms.runs_for(action, {}, [Path("a.pdf")])


@pytest.mark.parametrize(
    "action_id, values",
    [
        ("pdf.optimize", {"output": "C:/Windows/evil.pdf"}),
        ("pdf.rip", {"output_dir": "/etc"}),
        ("pdf.optimize", {"target": "/etc/passwd"}),
        ("pdf.optimize", {"nonsense": "1"}),
        ("pdf.compress", {"dpi": "100000"}),
        ("pdf.compress", {"dpi": "0"}),
        ("pdf.compress", {"quality": "many"}),
        ("pdf.compress", {"quality": {"a": 1}}),
        ("pdf.compress", {"quality": [1]}),
        ("pdf.lock", {}),
        ("video.cut", {}),
        ("video.gif", {"width": "100000"}),
        ("video.gif", {"fps": "0"}),
        ("video.convert", {"format": "../../x"}),
        ("video.louder", {"db": "nan"}),
        ("video.louder", {"db": "inf"}),
    ],
)
def test_bad_values_are_refused(action_id, values):
    with pytest.raises(ValidationError):
        action = forms.web_action(action_id)
        name = "a.pdf" if action.group == "pdf" else "a.mp4"
        forms.runs_for(action, values, [Path(name)])


def test_a_file_of_another_kind_is_refused():
    with pytest.raises(ValidationError, match="file type"):
        forms.runs_for(forms.web_action("images.strip"), {}, [Path("a.pdf")])


@pytest.mark.parametrize(
    "action_id", ["files.shred", "video.record", "audio.transcribe", "", "nope"]
)
def test_actions_off_the_page_are_refused(action_id):
    with pytest.raises(ValidationError):
        forms.web_action(action_id)


def test_a_password_too_long_for_a_pdf_is_refused_before_the_run(tmp_path):
    action = forms.web_action("pdf.lock")

    with pytest.raises(ValidationError, match="at most 40 characters"):
        forms.runs_for(action, {"password": "x" * 41}, [tmp_path / "a.pdf"])
    assert forms.runs_for(action, {"password": "x" * 40}, [tmp_path / "a.pdf"])
