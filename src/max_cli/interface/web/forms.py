"""The catalog as web forms, and a filled form as arguments for the operation.

The page never names a path: it sends the numbers of the files it uploaded.
Params that choose where a result goes don't appear, and are refused.
"""

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from max_cli.common.exceptions import ValidationError
from max_cli.common.file_kinds import kind_of
from max_cli.core.catalog import actions_for, get_action, group_names
from max_cli.core.catalog.runner import coerce_args
from max_cli.core.catalog.spec import PATH_KINDS, Action, Param, ParamKind, Surface

# Options about this computer, not about the result.
HIDDEN_PARAMS = frozenset({"workers", "recursive"})

# Labels for option names that don't read as words.
LABELS = {"max_dim": "Longest side", "dpi": "DPI", "to": "New format"}

EACH = "each"  # the action runs once per file
LIST = "list"  # one run takes all the files, in order
SET = "set"  # one run takes exactly this many files


def file_params(action: Action) -> list[Param]:
    return [param for param in action.params if param.kind == ParamKind.FILE]


def file_mode(action: Action) -> str:
    params = file_params(action)
    if len(params) > 1:
        return SET
    return LIST if params[0].multiple and not params[0].separate else EACH


def _fields(action: Action) -> list[Param]:
    return [
        param
        for param in action.params
        if param.kind not in PATH_KINDS and param.name not in HIDDEN_PARAMS
    ]


def _words(name: str) -> str:
    return LABELS.get(name) or name.replace("_", " ").replace("-", " ").capitalize()


def _field(param: Param) -> dict[str, Any]:
    return {
        "name": param.name,
        "label": _words(param.name),
        "kind": param.kind.value,
        "help": param.help,
        "default": None if param.required else param.resolved_default(),
        "choices": list(param.choices),
        "required": param.required,
        "advanced": param.advanced,
        "multiple": param.multiple,
        "minimum": param.minimum,
        "maximum": param.maximum,
    }


def web_actions() -> list[Action]:
    return [
        action for group in group_names() for action in actions_for(group, Surface.WEB)
    ]


def web_action(action_id: str) -> Action:
    """The action, when the page offers it."""
    for action in web_actions():
        if action.id == action_id:
            return get_action(action_id)
    raise ValidationError("The page doesn't offer this action.")


def describe(action: Action) -> dict[str, Any]:
    """One action as the page draws it."""
    return {
        "id": action.id,
        "title": _words(action.name),
        "summary": action.summary,
        "kinds": sorted(
            {kind for param in file_params(action) for kind in param.kinds}
        ),
        "mode": file_mode(action),
        "count": len(file_params(action)),
        "fields": [_field(param) for param in _fields(action)],
    }


def runs_for(
    action: Action, values: Mapping[str, Any], files: list[Path]
) -> list[dict[str, Any]]:
    """The arguments of each run the form asks for, checked."""
    options = _options(action, values)
    params = file_params(action)
    mode = file_mode(action)
    if not files:
        raise ValidationError("Add a file first.")
    for path in files:
        if kind_of(path) not in params[0].kinds:
            raise ValidationError(f"{path.name}: this action isn't for that file type.")
    if mode == SET and len(files) != len(params):
        raise ValidationError(f"This action needs exactly {len(params)} files.")
    if mode == EACH:
        runs = [
            {
                **options,
                params[0].name: [str(path)] if params[0].multiple else str(path),
            }
            for path in files
        ]
    elif mode == LIST:
        runs = [{**options, params[0].name: [str(path) for path in files]}]
    else:
        named = {param.name: str(path) for param, path in zip(params, files)}
        runs = [{**options, **named}]
    for run in runs:
        _check_limits(action, coerce_args(action, run))
    return runs


def _options(action: Action, values: Mapping[str, Any]) -> dict[str, Any]:
    fields = {param.name: param for param in _fields(action)}
    unknown = sorted(set(values) - set(fields))
    if unknown:
        raise ValidationError(f"Unknown option: {', '.join(unknown)}")
    return {name: _plain(fields[name], value) for name, value in values.items()}


def _plain(param: Param, value: Any) -> Any:
    """The value as text, a yes/no or a list of texts: JSON can hold more."""
    if param.multiple and isinstance(value, list):
        return [str(item) for item in value]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValidationError(f"{_words(param.name)}: not a value Max can use.")


def _check_limits(action: Action, args: Mapping[str, Any]) -> None:
    for param in action.params:
        value = args.get(param.name)
        # Said here and not by the field: a browser cuts a pasted password
        # to the limit without a word.
        if param.max_length is not None and len(str(value)) > param.max_length:
            raise ValidationError(
                f"{_words(param.name)} can have at most {param.max_length} characters."
            )
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        if not math.isfinite(value):  # "nan" passes any comparison below
            raise ValidationError(f"{_words(param.name)} must be a number.")
        if param.minimum is not None and value < param.minimum:
            raise ValidationError(
                f"{_words(param.name)} must be at least {param.minimum}."
            )
        if param.maximum is not None and value > param.maximum:
            raise ValidationError(
                f"{_words(param.name)} must be at most {param.maximum}."
            )
