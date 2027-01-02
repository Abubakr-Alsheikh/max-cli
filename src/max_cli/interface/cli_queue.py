import typer
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from max_cli.common.logger import console, log_error
from max_cli.core.engines.task_queue import TaskStatus, TaskType

app = typer.Typer(help="Manage background task queue")

CANCELLABLE_STATES = (TaskStatus.PENDING, TaskStatus.PAUSED, TaskStatus.RUNNING)
IDS_LISTED = 5  # a report names the tasks up to this many


def _get_engine():
    from max_cli.core.engines.task_manager import get_task_manager

    return get_task_manager()


def _show_worker(manager) -> None:
    """Whether a process runs the queue now, and how to start one."""
    if manager.worker_alive():
        console.print(
            "[green]A worker is running the queue[/green] "
            "[dim](the background worker or 'max queue process')[/dim]"
        )
    elif manager.get_pending():
        console.print(
            "[yellow]No worker is running.[/yellow] "
            "[dim]Run 'max queue start' to run the queue in the background.[/dim]"
        )


@app.command("status")
@app.command("s", hidden=True)
def queue_status() -> None:
    """List every task in the queue with its status and progress."""
    manager = _get_engine()
    stats = manager.get_stats()
    tasks = manager.get_all()

    if not tasks:
        console.print("[dim]Queue is empty.[/dim]")
        return

    table = Table(
        title=f"Task Queue ({stats['total']} total)",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("ID")
    table.add_column("Type")
    table.add_column("Title")
    table.add_column("Status")
    table.add_column("Progress")
    table.add_column("Created")

    for task in tasks:
        status_color = {
            TaskStatus.PENDING: "yellow",
            TaskStatus.RUNNING: "blue",
            TaskStatus.COMPLETED: "green",
            TaskStatus.FAILED: "red",
            TaskStatus.CANCELLED: "dim",
            TaskStatus.PAUSED: "cyan",
        }.get(task.status, "white")

        table.add_row(
            task.id,
            task.type.value,
            task.title or task.description[:40],
            f"[{status_color}]{task.status.value}[/{status_color}]",
            f"{task.progress:.0f}%",
            task.created_at[:19],
        )

    console.print(table)

    summary = Text()
    summary.append(f"Pending: {stats['pending']}  ", style="yellow")
    summary.append(f"Running: {stats['running']}  ", style="blue")
    summary.append(f"Failed: {stats['failed']}  ", style="red")
    console.print(summary)
    _show_worker(manager)


@app.command("history")
@app.command("h", hidden=True)
def queue_history(
    limit: int = typer.Option(20, "--limit", "-n", help="Number of history items"),
    task_type: str = typer.Option(None, "--type", "-t", help="Filter by task type"),
) -> None:
    """Show finished tasks, newest first."""
    try:
        tt = TaskType(task_type) if task_type else None
    except ValueError:
        valid_types = ", ".join(t.value for t in TaskType)
        console.print(f"[red]Unknown task type '{task_type}'.[/red]")
        console.print(f"[dim]Valid types: {valid_types}[/dim]")
        raise typer.Exit(1) from None
    history = _get_engine().get_history(limit=limit, task_type=tt)

    if not history:
        console.print("[dim]No history.[/dim]")
        return

    table = Table(
        title=f"Task History ({len(history)} items)",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("ID")
    table.add_column("Type")
    table.add_column("Title")
    table.add_column("Status")
    table.add_column("Completed")

    for task in history:
        status_color = "green" if task.status == TaskStatus.COMPLETED else "red"
        table.add_row(
            task.id,
            task.type.value,
            task.title or task.description[:40],
            f"[{status_color}]{task.status.value}[/{status_color}]",
            task.completed_at[:19] if task.completed_at else "N/A",
        )

    console.print(table)


def _pick_tasks(
    manager, task_ids: list[str], every: bool, states: tuple[TaskStatus, ...]
) -> list[str]:
    """The ids to act on: every task in `states` for `--all`, else each
    given id or the start of one ("3fa2" for 3fa2c1d0). Exits 1 on an id
    that matches no task, or several."""
    queued = manager.get_all()
    if every:
        return [task.id for task in queued if task.status in states]
    if not task_ids:
        log_error("Name one or more task IDs (see 'max queue status'), or use --all.")
        raise typer.Exit(1)
    picked = []
    for given in task_ids:
        matches = [task.id for task in queued if task.id == given] or [
            task.id for task in queued if task.id.startswith(given)
        ]
        if len(matches) != 1:
            problem = "matches no queued task" if not matches else "matches several"
            log_error(f"Task {given} {problem}. 'max queue status' lists the IDs.")
            raise typer.Exit(1)
        picked.append(matches[0])
    return picked


def _report(
    done: list[str], asked: list[str], verb: str, past: str, every: bool
) -> None:
    if every and not asked:
        console.print(f"[dim]No task to {verb}.[/dim]")
        return
    if done:
        named = f": {', '.join(done)}" if len(done) <= IDS_LISTED else ""
        console.print(f"[green]{past} {_count(len(done))}{named}[/green]")
    skipped = [task_id for task_id in asked if task_id not in done]
    if skipped:
        log_error(f"Couldn't {verb} {', '.join(skipped)}: not in a state for it.")


def _count(number: int) -> str:
    return f"{number} task{'s' if number != 1 else ''}"


@app.command("cancel")
@app.command("c", hidden=True)
def queue_cancel(
    task_ids: list[str] = typer.Argument(
        None, help="Task IDs, or their first letters (see 'max queue status')"
    ),
    every: bool = typer.Option(
        False, "--all", "-a", help="Cancel every waiting, paused and running task"
    ),
    force: bool = typer.Option(False, "--force", help="Skip confirmation"),
) -> None:
    """Cancel pending, paused or running tasks.

    The background worker stops a running task's FFmpeg within 2 seconds
    and deletes its unfinished output.
    """
    from max_cli.interface.confirm import skip_confirmation

    manager = _get_engine()
    picked = _pick_tasks(manager, task_ids or [], every, CANCELLABLE_STATES)
    if every and picked and not skip_confirmation(force):
        from rich.prompt import Confirm

        if not Confirm.ask(f"Cancel {_count(len(picked))}?"):
            console.print("[dim]Nothing cancelled.[/dim]")
            return
    _report(manager.cancel_tasks(picked), picked, "cancel", "Cancelled", every)


@app.command("pause")
def queue_pause(
    task_ids: list[str] = typer.Argument(
        None, help="Task IDs, or their first letters (see 'max queue status')"
    ),
    every: bool = typer.Option(False, "--all", "-a", help="Pause every waiting task"),
) -> None:
    """Hold waiting tasks back; the running task keeps going."""
    manager = _get_engine()
    picked = _pick_tasks(manager, task_ids or [], every, (TaskStatus.PENDING,))
    _report(manager.pause_tasks(picked), picked, "pause", "Paused", every)


@app.command("resume")
def queue_resume(
    task_ids: list[str] = typer.Argument(
        None, help="Task IDs, or their first letters (see 'max queue status')"
    ),
    every: bool = typer.Option(False, "--all", "-a", help="Resume every paused task"),
) -> None:
    """Put paused tasks back in line."""
    manager = _get_engine()
    picked = _pick_tasks(manager, task_ids or [], every, (TaskStatus.PAUSED,))
    _report(manager.resume_tasks(picked), picked, "resume", "Resumed", every)
    _show_worker(manager)


@app.command("retry")
@app.command("r", hidden=True)
def queue_retry(
    task_id: str = typer.Argument(..., help="Task ID to retry"),
) -> None:
    """Put a failed or finished task back in the queue as pending."""
    task = _get_engine().retry(task_id)
    if task:
        console.print(f"[green]Retrying task {task_id}: {task.title}[/green]")
    else:
        console.print(f"[red]Task {task_id} not found or still running[/red]")
        raise typer.Exit(1)


@app.command("clear")
@app.command("cl", hidden=True)
def queue_clear(
    all_tasks: bool = typer.Option(False, "--all", "-a", help="Clear all tasks"),
    # No -f short flag: everywhere else -f means --force.
    failed_only: bool = typer.Option(False, "--failed", help="Clear failed tasks only"),
    force: bool = typer.Option(False, "--force", help="Skip confirmation"),
) -> None:
    """Remove pending tasks (or all, or only failed ones) from the queue."""
    if not force:
        from rich.prompt import Confirm

        if not Confirm.ask("Clear queue?"):
            console.print("[dim]Cancelled.[/dim]")
            return

    manager = _get_engine()
    if all_tasks:
        count = manager.clear()
        console.print(f"[green]Cleared {count} tasks[/green]")
    elif failed_only:
        count = manager.clear(status=TaskStatus.FAILED)
        console.print(f"[green]Cleared {count} failed tasks[/green]")
    else:
        count = manager.clear(status=TaskStatus.PENDING)
        console.print(f"[green]Cleared {count} pending tasks[/green]")


@app.command("process")
@app.command("p", hidden=True)
def queue_process(
    max_tasks: int = typer.Option(
        0, "--max", "-n", help="Max tasks to process (0=all)"
    ),
) -> None:
    """Run pending tasks now, in this terminal."""
    from max_cli.core.engines.task_manager import TaskManagerError

    console.print("[bold]Processing queue...[/bold]")
    try:
        count = _get_engine().process_now(max_tasks=max_tasks)
    except TaskManagerError as e:
        console.print(f"[yellow]{e}[/yellow]")
        return
    console.print(f"[green]Processed {count} tasks[/green]")


@app.command("start")
def queue_start() -> None:
    """Run the queue in the background; closing the terminal doesn't stop it."""
    from max_cli.core.engines.background_worker import (
        start_background_worker,
        worker_log_path,
    )

    if start_background_worker():
        console.print("[green]Started the background worker.[/green]")
        console.print(
            f"[dim]'max queue status' shows the tasks; its log: {worker_log_path()}[/dim]"
        )
    else:
        console.print("[dim]A worker is already running the queue.[/dim]")


@app.command("worker", hidden=True)
def queue_worker() -> None:
    """The background worker itself: runs the queue until it stays empty."""
    from max_cli.core.engines.background_worker import lower_priority
    from max_cli.core.engines.task_manager import WORKER_IDLE_EXIT_SECONDS

    lower_priority()
    ran = _get_engine().run_until_idle(idle_seconds=WORKER_IDLE_EXIT_SECONDS)
    if ran is None:
        console.print("Another worker is running the queue.")
    else:
        console.print(f"Ran {ran} tasks.")


@app.command("stats")
def queue_stats() -> None:
    """Show task counts by status and by type."""
    stats = _get_engine().get_stats()

    panel_lines = [
        f"Total in queue:  [bold]{stats['total']}[/bold]",
        f"  Pending:       [yellow]{stats['pending']}[/yellow]",
        f"  Running:       [blue]{stats['running']}[/blue]",
        f"  Paused:        [cyan]{stats['paused']}[/cyan]",
        f"  Failed:        [red]{stats['failed']}[/red]",
        "",
        "By type:",
    ]
    for type_name, count in stats.get("by_type", {}).items():
        panel_lines.append(f"  {type_name}: {count}")

    console.print(Panel("\n".join(panel_lines), title="Queue Statistics"))
