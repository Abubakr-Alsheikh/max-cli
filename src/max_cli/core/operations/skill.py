"""Install the agent skill that ships with Max (`skills/max-cli/SKILL.md`), so
other AI agents know Max is here and how to use it."""

from pathlib import Path

from max_cli.common.atomic import atomic_write_text
from max_cli.common.exceptions import ValidationError
from max_cli.core.operations.result import ActionResult

SKILL_NAME = "max-cli"
SKILL_FILE = "SKILL.md"
CLAUDE = "claude"
AGENTS = "agents"
# Where each kind of agent looks, under the home folder or a project.
SKILL_FOLDERS = {
    CLAUDE: Path(".claude") / "skills",
    AGENTS: Path(".agents") / "skills",
}


def skill_source() -> Path:
    """The skill inside the installed package."""
    return Path(__file__).parents[2] / "skills" / SKILL_NAME / SKILL_FILE


def skill_text() -> str:
    return skill_source().read_text(encoding="utf-8")


def install(targets: list[str], base: Path, force: bool = False) -> ActionResult:
    """Write the skill for each target under `base` (the home folder or a
    project). A copy that differs is replaced only with `force`: it may be
    an older version, or one the user edited."""
    unknown = sorted(set(targets) - set(SKILL_FOLDERS))
    if unknown:
        raise ValidationError(
            f"Unknown agent: {', '.join(unknown)}. Pick from {', '.join(SKILL_FOLDERS)}."
        )
    text = skill_text()
    paths = [base / SKILL_FOLDERS[name] / SKILL_NAME / SKILL_FILE for name in targets]
    changed = changed_copies(targets, base)
    if changed and not force:
        listed = ", ".join(str(path) for path in changed)
        raise ValidationError(f"A different copy is there already: {listed}")
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, text)
    return ActionResult(ok=True, message="Skill installed", output_files=paths)


def changed_copies(targets: list[str], base: Path) -> list[Path]:
    """Installed copies whose text isn't this version's."""
    text = skill_text()
    paths = [base / SKILL_FOLDERS[name] / SKILL_NAME / SKILL_FILE for name in targets]
    return [
        path
        for path in paths
        if path.is_file() and path.read_text(encoding="utf-8") != text
    ]
