"""`max skill`: teach other AI agents (Claude Code, Codex, ...) to use Max."""

import sys
from pathlib import Path
from typing import Optional

import typer

from max_cli.common.exceptions import MaxError
from max_cli.common.logger import console, log_error, log_success

app = typer.Typer(
    help="Teach other AI agents to use Max.",
    no_args_is_help=True,
)


@app.command("install")
def install_skill(
    agent: Optional[list[str]] = typer.Option(
        None,
        "--agent",
        "-a",
        help="claude (Claude Code) or agents (the shared folder Codex and others "
        "read). Repeat for several. Default: both.",
    ),
    project: bool = typer.Option(
        False, "--project", help="Install for the current folder's project only."
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="Replace a different copy without asking."
    ),
) -> None:
    """Install Max's skill, so AI agents on this computer know how to use Max."""
    from rich.prompt import Confirm

    from max_cli.core.operations import skill
    from max_cli.interface.confirm import skip_confirmation

    targets = list(dict.fromkeys(agent or skill.SKILL_FOLDERS))
    base = Path.cwd() if project else Path.home()
    try:
        known = [name for name in targets if name in skill.SKILL_FOLDERS]
        changed = skill.changed_copies(known, base)
        replace = skip_confirmation(force)
        if changed and not replace:
            for path in changed:
                console.print(str(path), markup=False, highlight=False)
            replace = Confirm.ask("Replace this older or edited copy?")
            if not replace:
                raise typer.Exit(1)
        result = skill.install(targets, base, force=replace)
    except (MaxError, OSError) as e:
        log_error(str(e))
        raise typer.Exit(1) from None
    for path in result.output_files:
        console.print(str(path), markup=False, highlight=False)
    log_success("Skill installed. Start a new agent session to pick it up.")


@app.command("show")
def show_skill() -> None:
    """Print the skill, to paste into an agent that has no skills folder."""
    from max_cli.core.operations import skill

    # Raw text: Rich would wrap lines and read [brackets] as markup.
    sys.stdout.write(skill.skill_text())
