"""Every ported CLI group matches its catalog entries (PLANS/active/command-catalog.md, Q1).

The Typer commands stay hand-written. These tests fail when a command and its
catalog action disagree on options, spellings, defaults or queue support, or
when an action's operation takes different arguments.
"""

import importlib
import inspect
from pathlib import Path
from typing import Any

import pytest
import typer

from max_cli.core.catalog import GROUP_MODULES, load_group
from max_cli.core.catalog.runner import _operation
from max_cli.core.catalog.spec import Action, Danger, Setting
from max_cli.core.cli.registry import _GROUPS

QUEUE_OPTION = "queue"
# --force skips the CLI's own prompt. The dashboard and the agent ask based on
# the action's danger instead, so only dangerous actions may have it.
FORCE_OPTION = "force"
CONFIRM_DANGERS = {Danger.MOVES, Danger.OVERWRITES, Danger.DELETES}
# A batch-ready action (an `each` param) takes several files, a folder or a
# pattern: --recursive looks in subfolders, --redo runs files whose result
# exists (only where the catalog knows the result's name).
RECURSIVE_OPTION = "recursive"
REDO_OPTION = "redo"
# Groups whose Typer flags match their catalog entries. `max grab download`
# calls its operation too, but keeps flags such as --video/--audio and
# --no-meta that scripts rely on, so only its operation is checked.
CLI_CHECKED_GROUPS = ("video", "images", "pdf", "files", "audio", "tools")


def _cli_commands(group_name: str) -> dict[str, Any]:
    module = importlib.import_module(_GROUPS[group_name].module)
    click_group = typer.main.get_command(module.app)
    return {
        name: command
        for name, command in click_group.commands.items()
        if not command.hidden
    }


def _normalize(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    return str(value) if isinstance(value, Path) else value


CASES = [
    (group_name, action)
    for group_name in GROUP_MODULES
    for action in load_group(group_name).actions
]
CLI_CASES = [case for case in CASES if case[0] in CLI_CHECKED_GROUPS]


@pytest.mark.parametrize("group_name", CLI_CHECKED_GROUPS)
def test_every_visible_command_has_an_action(group_name):
    commands = set(_cli_commands(group_name))
    actions = {action.name for action in load_group(group_name).actions}
    assert commands == actions


@pytest.mark.parametrize(
    "group_name, action", CLI_CASES, ids=[action.id for _, action in CLI_CASES]
)
def test_cli_options_match_the_catalog(group_name: str, action: Action):
    command = _cli_commands(group_name)[action.name]
    # A hidden option is a no-op kept for old scripts (`audio clear
    # --keep-duration`); the catalog leaves it out.
    cli_params = {
        param.name: param
        for param in command.params
        if not getattr(param, "hidden", False)
    }

    has_queue = cli_params.pop(QUEUE_OPTION, None) is not None
    assert has_queue == action.queueable
    if cli_params.pop(FORCE_OPTION, None) is not None:
        assert action.danger in CONFIRM_DANGERS, "--force on a harmless action"
    if RECURSIVE_OPTION not in {param.name for param in action.params}:
        has_recursive = cli_params.pop(RECURSIVE_OPTION, None) is not None
        assert has_recursive == (action.each_param() is not None)
    has_redo = cli_params.pop(REDO_OPTION, None) is not None
    assert has_redo == (action.each_param() is not None and bool(action.output_name))
    assert list(cli_params) == [param.name for param in action.params]

    for param in action.params:
        cli_param = cli_params[param.name]
        assert cli_param.required == param.required, param.name
        takes_list = (
            bool(getattr(cli_param, "multiple", False)) or cli_param.nargs == -1
        )
        assert takes_list == (param.multiple or param.each), param.name
        if not param.required:
            # A Setting default: the CLI read the same setting at import time.
            expected = _normalize(param.resolved_default())
            given = _normalize(cli_param.default)
            # Click before 8.2 takes no default for several arguments: the
            # command fills it in (test_cli_images.py checks).
            filled_in = cli_param.nargs == -1 and not given
            assert filled_in or given == expected, param.name
        if param.cli:
            assert set(cli_param.opts) == set(param.cli), param.name
        else:
            assert cli_param.param_type_name == "argument", param.name


@pytest.mark.parametrize(
    "group_name, action", CASES, ids=[action.id for _, action in CASES]
)
def test_operation_arguments_match_the_catalog(group_name: str, action: Action):
    signature = inspect.signature(_operation(action))
    op_params = {
        name: param
        for name, param in signature.parameters.items()
        if param.kind is not inspect.Parameter.KEYWORD_ONLY
    }
    assert list(op_params) == [param.name for param in action.params]
    earlier_has_default = False
    for param in action.params:
        op_default = op_params[param.name].default
        if param.required:
            # Python needs a default after a defaulted argument (`images
            # convert` has target="." then a required --to); None is it.
            allowed = (
                (inspect.Parameter.empty, None)
                if earlier_has_default
                else (inspect.Parameter.empty,)
            )
            assert op_default in allowed, param.name
        elif isinstance(param.default, Setting):
            # The operation reads the setting itself when given None.
            assert op_default is None, param.name
        else:
            assert _normalize(op_default) == _normalize(param.default), param.name
        earlier_has_default = earlier_has_default or not param.required
