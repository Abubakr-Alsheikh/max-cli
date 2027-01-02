"""`max history`: what Max did, from the activity log the dashboard's History
tab shows. `max files history` lists the changes `max files undo` can reverse,
and `max grab history` the downloads."""

from typing import Optional

import typer
from rich import box
from rich.table import Table
from rich.text import Text

from max_cli.common.activity_log import KIND_LABELS, KINDS, ActivityLog
from max_cli.common.logger import console, log_error

app = typer.Typer(
    help="Show what Max did, from any terminal, the dashboard or the AI.",
    invoke_without_command=True,
)

KIND_NAMES = ", ".join(category for _label, category in KINDS)
# How each state looks: mark, colour. Anything else ran and has no end yet.
LOOKS = {"success": ("OK", "green"), "failed": ("XX", "red")}
OTHER_LOOK = ("--", "yellow")


@app.callback()
def history(
    ctx: typer.Context,
    limit: int = typer.Option(
        20, "--limit", "-n", min=1, max=ActivityLog.MAX_ENTRIES, help="Rows to show."
    ),
    kind: Optional[str] = typer.Option(
        None, "--kind", "-k", help=f"Only one kind: {KIND_NAMES}."
    ),
    failed: bool = typer.Option(False, "--failed", help="Only what failed."),
    search: str = typer.Option(
        "", "--search", "-s", help="Only entries with this name, file or message."
    ),
) -> None:
    """Show what Max did lately, newest first."""
    if ctx.invoked_subcommand is not None:
        return
    category = "download" if kind == "grab" else kind
    if category is not None and category not in KIND_LABELS:
        log_error(f"Unknown kind. Choose one of: {KIND_NAMES}.")
        raise typer.Exit(1)
    entries = ActivityLog().get_entries(
        limit=ActivityLog.MAX_ENTRIES,
        category_filter=category,
        status_filter="failed" if failed else None,
    )
    if search.strip():
        entries = [entry for entry in entries if entry.mentions(search)]
    if not entries:
        console.print("[dim]Nothing to show.[/dim]")
        return
    table = Table(box=box.SIMPLE)
    table.add_column("", no_wrap=True)
    table.add_column("When", no_wrap=True)
    table.add_column("What", style="cyan", no_wrap=True)
    table.add_column("Details", overflow="fold")
    table.add_column("Took", justify="right", no_wrap=True)
    for entry in entries[:limit]:
        mark, colour = LOOKS.get(entry.status, OTHER_LOOK)
        # Text: a file named "a [red].png" is not markup.
        table.add_row(
            Text(mark, style=colour),
            entry.timestamp[:16].replace("T", " "),
            Text(f"{entry.category} {entry.action}"),
            Text(entry.summary),
            entry.took,
        )
    console.print(table)
    if len(entries) > limit:
        console.print(f"[dim]{len(entries) - limit} more; -n shows them.[/dim]")
