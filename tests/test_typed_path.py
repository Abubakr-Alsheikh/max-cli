"""Paths pasted with quotes around them (Explorer's Ctrl+Shift+C)."""

from pathlib import Path

import pytest

from max_cli.common.typed_path import typed_path, unquoted
from max_cli.core.catalog import get_action
from max_cli.core.catalog.batch import expand_each, is_batch
from max_cli.core.catalog.runner import coerce_args


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('"C:\\My Photos\\a.png"', "C:\\My Photos\\a.png"),
        (" '/tmp x/a.png' ", "/tmp x/a.png"),
        ("plain.png", "plain.png"),
        ('"unfinished.png', '"unfinished.png'),
        ("it's.png", "it's.png"),
        ('""', '""'),  # not an empty path, which would mean the current folder
        ('"', '"'),
    ],
)
def test_unquoted(text, expected):
    assert unquoted(text) == expected


def test_home_expands_inside_quotes():
    assert typed_path('"~/a.png"') == Path.home() / "a.png"


def test_a_form_takes_quoted_paths(tmp_path):
    action = get_action("images.compress")
    args = coerce_args(action, {"target": f'"{tmp_path}"'})
    assert args["target"] == [tmp_path]


def test_a_list_takes_quoted_paths(tmp_path):
    first, second = tmp_path / "a b.pdf", tmp_path / "c.pdf"
    args = coerce_args(get_action("pdf.merge"), {"inputs": f'"{first}"; "{second}"'})
    assert args["inputs"] == [first, second]


def test_a_batch_takes_a_quoted_folder(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    action = get_action("video.compress")
    raw = {"target": f'"{tmp_path}"'}

    assert is_batch(action, raw)
    assert expand_each(action, raw).files == [clip]
    assert not is_batch(action, {"target": f'"{clip}"'})
