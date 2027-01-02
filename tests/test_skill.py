"""The skill Max ships for other AI agents, and `max skill` that installs it."""

import re
import shlex
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from max_cli.common.exceptions import ValidationError
from max_cli.core.cli.registry import _GROUPS
from max_cli.core.operations import skill
from max_cli.interface.cli_skill import app

runner = CliRunner(env={"NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "200"})
MAX_DESCRIPTION = 1024  # the Agent Skills format's limit
# Not `max <group> <command>`: the program itself and its bare forms.
BARE = {"", "--version", "--help"}


def _commands() -> list[str]:
    """Each `max ...` the skill names in backticks."""
    found = re.findall(r"`max ?([^`]*)`", skill.skill_text())
    return sorted({text for text in found if text not in BARE and "<" not in text})


@pytest.mark.parametrize("text", _commands())
def test_every_command_in_the_skill_exists(text):
    import importlib

    words = shlex.split(text)
    group = typer.main.get_command(
        importlib.import_module(_GROUPS[words[0]].module).app
    )
    if len(words) == 1 or words[1] == "...":
        return
    if words[1].startswith("-"):  # a group that is a command: history --failed
        command, words = group, [words[0], *words]
    else:
        command = group.commands[words[1]]
    known = {spelling for param in command.params for spelling in param.opts}
    used = {word for word in words[2:] if word.startswith("-")}
    assert used <= known


def test_the_skill_names_enough_commands_to_check():
    assert len(_commands()) > 30


def test_frontmatter_follows_the_format():
    head = skill.skill_text().split("---")[1]
    fields = dict(re.findall(r"^(\w+): (.+)$", head, flags=re.MULTILINE))

    assert fields["name"] == skill.SKILL_NAME == skill.skill_source().parent.name
    assert len(fields["description"]) <= MAX_DESCRIPTION
    assert ": " not in fields["description"]  # it would break the YAML


def test_install_writes_both_folders(tmp_path):
    result = skill.install([skill.CLAUDE, skill.AGENTS], tmp_path)

    assert result.output_files == [
        tmp_path / ".claude/skills/max-cli/SKILL.md",
        tmp_path / ".agents/skills/max-cli/SKILL.md",
    ]
    for path in result.output_files:
        assert path.read_text(encoding="utf-8") == skill.skill_text()


def test_installing_again_is_fine_but_an_edited_copy_needs_force(tmp_path):
    copy = skill.install([skill.CLAUDE], tmp_path).output_files[0]
    skill.install([skill.CLAUDE], tmp_path)
    copy.write_text("mine", encoding="utf-8")

    with pytest.raises(ValidationError):
        skill.install([skill.CLAUDE, skill.AGENTS], tmp_path)
    assert copy.read_text(encoding="utf-8") == "mine"
    assert not (tmp_path / ".agents").exists()

    skill.install([skill.CLAUDE], tmp_path, force=True)
    assert copy.read_text(encoding="utf-8") == skill.skill_text()


def test_cli_installs_into_the_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["install", "--project", "--agent", "claude"])

    assert result.exit_code == 0, result.output
    assert (tmp_path / ".claude/skills/max-cli/SKILL.md").is_file()
    assert not (tmp_path / ".agents").exists()


@pytest.mark.parametrize(("answer", "code"), [("n\n", 1), ("y\n", 0)])
def test_cli_asks_before_replacing_an_edited_copy(tmp_path, monkeypatch, answer, code):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    copy = tmp_path / ".claude/skills/max-cli/SKILL.md"
    copy.parent.mkdir(parents=True)
    copy.write_text("mine", encoding="utf-8")

    result = runner.invoke(app, ["install", "-a", "claude"], input=answer)

    assert result.exit_code == code
    assert (copy.read_text(encoding="utf-8") == "mine") == (code == 1)


def test_cli_refuses_an_unknown_agent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["install", "--project", "-a", "nope"])
    assert result.exit_code == 1
    assert list(tmp_path.iterdir()) == []


def test_show_prints_the_whole_skill():
    assert runner.invoke(app, ["show"]).output == skill.skill_text()
