import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.css.query import NoMatches
from textual.driver import Driver
from textual.notifications import SeverityLevel
from textual.widget import Widget
from textual.widgets import Footer

from max_cli.interface.tui.commands import GROUP_PAGES, ActionCommands
from max_cli.interface.tui.messages import AskAI, OpenFile, OpenPage, RunAgain
from max_cli.interface.tui.sync_output import with_synchronized_output
from max_cli.interface.tui.theme import MAX_CYBER, THEME_NAME
from max_cli.interface.tui.tool_pages import TOOL_PAGES
from max_cli.interface.tui.ui_prefs import load_prefs, save_pref
from max_cli.interface.tui.widgets.action_form import ActionForm
from max_cli.interface.tui.widgets.activity_panel import ActivityPanel
from max_cli.interface.tui.widgets.ai_panel import AIPanel
from max_cli.interface.tui.widgets.download_panel import DownloadPanel
from max_cli.interface.tui.widgets.extras_panel import ExtrasPanel
from max_cli.interface.tui.widgets.home_panel import HomePanel
from max_cli.interface.tui.widgets.jobs_drawer import JobsDrawer
from max_cli.interface.tui.widgets.settings_panel import SettingsPanel
from max_cli.interface.tui.widgets.sidebar import (
    SECTION_KEYS,
    SECTIONS,
    SETTINGS_KEY,
    SETTINGS_KEY_NAME,
    Badge,
    Sidebar,
)
from max_cli.interface.tui.widgets.tool_page import ToolPage

# Panels whose data changes on its own (queue, history, disk use ...).
REFRESHABLE_PANEL_IDS = (
    "#activity-panel",
    "#home-panel",
)
# Below this width the sidebar shows icons only.
AUTO_COMPACT_COLUMNS = 100
BACK_HISTORY_LIMIT = 20
BADGE_REFRESH_SECONDS = 2.0
WORKER_RESTART_SECONDS = 10.0  # between starts of the background worker
# A queued job that ended: the notice's title and severity, by task status.
ENDED_JOB_NOTICES: dict[str, tuple[str, SeverityLevel]] = {
    "completed": ("Job finished", "information"),
    "failed": ("Job failed", "error"),
}
JOB_ERROR_SHOWN = 120  # characters of a failed job's error in its notice
REMOVED_SETTINGS_NOTICE_SECONDS = 12
PREF_LAST_PAGE = "last_page"
PREF_THEME = "theme"
# Pages that were merged away, and where a saved last page now goes.
RENAMED_PAGES = {
    "config": "settings",
    "system": "settings",
    "analytics": "home",
    # Every action has its group's page now (PLANS/active/dashboard-tool-pages.md).
    "tools": "home",
    # Queue and History became the Activity page's tabs.
    "queue": "activity",
    "history": "activity",
    # The AI page with the agent replaced Chat (2026-10-02).
    "chat": "ai",
}
# True when you left the sidebar showing names. A new name, not the earlier
# "sidebar_collapsed": that one was saved while icons were the default, and
# must not keep the sidebar folded now that it starts open (2026-10-02).
PREF_SIDEBAR_OPEN = "sidebar_open"
# Shown on the help screen after the page list.
GLOBAL_KEYS = [
    ("Esc", "Back to the sidebar"),
    ("Alt+Left", "Previous page"),
    ("J", "Show or hide running and queued jobs"),
    ("Ctrl+B", "Collapse or expand the sidebar"),
    ("Ctrl+P", "Find any action or page by name; themes"),
    ("r", "Refresh this page"),
    ("Ctrl+L", "Ask the AI"),
    ("Ctrl+Y", "Fill in the last action again, without running it"),
    ("Ctrl+G", "Open the folder of the last result"),
    ("?", "This help"),
    ("q", "Quit"),
]

# They work while you type in a field.
FORM_KEYS = [
    ("Ctrl+O", "Browse for the file"),
    ("Ctrl+N", "Next action on the page"),
    ("Ctrl+R", "Run"),
    ("Ctrl+T", "Add to the queue"),
    ("Ctrl+C", "Copy the selected text, else clear the field"),
    ("Ctrl+Z", "Bring back the cleared text"),
]


def _app_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("max-cli")
    except PackageNotFoundError:
        return ""


# What run() returns when the user picked Update: dashboard.py then updates.
UPDATE_RESULT = "update"
UPDATE_NOTICE_SECONDS = 15


class MaxDashboardApp(App):
    """Interactive dashboard for Max CLI."""

    COMMANDS = App.COMMANDS | {ActionCommands}

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("question_mark", "help", "Help"),
        ("ctrl+b", "toggle_sidebar", "Sidebar"),
        Binding("escape", "focus_sidebar", "Sidebar", show=False),
        Binding("alt+left", "previous_page", "Back", show=False),
        ("j", "toggle_jobs", "Jobs"),
        Binding("ctrl+c", "stop_or_hint", show=False, system=True),
        Binding("ctrl+l", "ask", "Ask the AI", show=False),
        Binding("ctrl+y", "refill_last", "Last action again", show=False),
        Binding("ctrl+g", "open_result", "Open the result's folder", show=False),
        # A form or page handles these itself when it has the focus. Here they
        # work from the sidebar too: after a number key the focus stays there.
        Binding("ctrl+r", "on_page('run_form')", "Run", show=False),
        Binding("ctrl+t", "on_page('queue_form')", "Queue", show=False),
        Binding("ctrl+o", "on_page('browse')", "Browse", show=False),
        Binding("ctrl+n", "on_page('next_action')", "Next action", show=False),
        # Number keys (and "," for Settings) jump to pages. Typing in an
        # input still types them: the focused input handles the key first.
        *(
            Binding(
                SETTINGS_KEY_NAME if key == SETTINGS_KEY else key,
                f"goto('{section_id}')",
                show=False,
            )
            for section_id, key in SECTION_KEYS.items()
        ),
    ]

    CSS = """
    MaxDashboardApp {
        layout: vertical;
        background: $panel;
    }

    /* Screen paints the theme's near-black $background by default. Any spot
       not yet repainted during a scroll showed through as a black block. */
    Screen {
        background: $panel;
    }

    #main-horizontal {
        height: 1fr;
    }

    #content {
        width: 1fr;
        height: 1fr;
    }

    /* Every page scrolls when it's taller than the terminal. Pages start
       hidden; navigate() shows one. Shown all at once for the first frame,
       a page that takes focus on show (Download) grabbed the keyboard. */
    #content > * {
        display: none;
        padding: 1 2;
        height: 1fr;
        overflow-y: auto;
        background: $panel;
    }

    /* The AI page scrolls its conversation itself, so the input under it
       stays in view. */
    #content > #ai-panel {
        overflow-y: hidden;
    }

    Footer {
        dock: bottom;
        height: auto;
    }

    DataTable {
        height: 1fr;
        min-height: 8;
        border: solid $border;
    }
    /* The Download page pages its history instead of scrolling it; the rule
       above would make it a tall inner scroll area. */
    #download-history-table, #history-table, #undo-table {
        height: auto;
        min-height: 0;
        border: none;
    }

    Button {
        min-width: 12;
    }
    /* The sidebar's expand button is one character; the app CSS wins over
       the sidebar's own styles, so the exception lives here. */
    Sidebar #sidebar-toggle {
        min-width: 5;
    }
    #sidebar .sidebar-btn {
        min-width: 0;
    }
    Button:hover {
        text-style: bold;
    }
    #sidebar .sidebar-btn {
        min-width: 0;
    }


    /* ══════════════════════════════════════════════════════
       HISTORY PANEL
       ══════════════════════════════════════════════════════ */

    #history-title {
        text-style: bold;
    }
    #history-detail {
        height: auto;
        border: round $border;
        background: $surface;
        padding: 1;
        margin: 1 0;
    }
    #history-count {
        color: $text-muted;
        margin: 0 0 0 1;
    }
    """

    def compose(self) -> ComposeResult:
        with Horizontal(id="main-horizontal"):
            yield Sidebar(id="sidebar", version=_app_version())
            with Container(id="content"):
                yield HomePanel(id="home-panel")
                yield DownloadPanel(id="download-panel")
                for spec in TOOL_PAGES:
                    yield ToolPage(spec, id=f"{spec.page_id}-panel")
                yield ActivityPanel(id="activity-panel")
                yield ExtrasPanel(id="extras-panel")
                yield SettingsPanel(id="settings-panel")
                yield AIPanel(id="ai-panel")
        yield JobsDrawer(id="jobs")
        yield Footer()

    def __init__(self) -> None:
        super().__init__()
        self.register_theme(MAX_CYBER)
        saved = load_prefs().get(PREF_THEME)
        self.theme = saved if saved in self.available_themes else THEME_NAME

    def get_driver_class(self) -> type[Driver]:
        return with_synchronized_output(super().get_driver_class())

    def on_mount(self) -> None:
        prefs = load_prefs()
        # Ctrl+P can switch themes; remember the choice.
        self.theme_changed_signal.subscribe(
            self, lambda theme: save_pref(PREF_THEME, theme.name)
        )
        self._back: list[str] = []
        # Queued jobs running or waiting at the last check, by id: one that
        # leaves the list has ended, and gets a notice (_announce_ended_jobs).
        self._watched_jobs: set[str] = set()
        self._current = ""
        # The last form that ran, for Ctrl+Y, and what it made, for Ctrl+G.
        self._last_form: Optional[tuple[str, dict[str, Any]]] = None
        self._last_result: Optional[Path] = None
        # The sidebar starts open, then stays as you last left it.
        self._user_compact = not prefs.get(PREF_SIDEBAR_OPEN, True)
        # Failures that happen from now on get a badge on History.
        self._history_seen = datetime.now().isoformat()
        self._apply_compact()
        start_page = str(prefs.get(PREF_LAST_PAGE) or "home")
        start_page = RENAMED_PAGES.get(start_page, start_page)
        known = {section_id for section_id, _icon, _label in SECTIONS}
        self.navigate(start_page if start_page in known else "home", remember=False)
        self.query_one(Sidebar).focus_nav()
        self._point_out_removed_settings()
        self._check_for_update()
        self.set_interval(2.0, self._refresh_active_panel)
        self.set_interval(BADGE_REFRESH_SECONDS, self._refresh_badges)
        self._worker_started_at: Optional[float] = None
        self._keep_queue_running()

    def _check_for_update(self) -> None:
        """Ask PyPI in a thread, at most once a day (core/engines/updates.py)."""
        from max_cli.config import settings

        if settings.UPDATE_CHECK:
            self.run_worker(self._fetch_update, thread=True, group="update-check")

    def _fetch_update(self) -> None:
        from max_cli.core.engines import updates

        status = updates.check()
        if status.available:
            self.call_from_thread(self._announce_update, status.latest, status.current)

    def _announce_update(self, latest: str, current: str) -> None:
        self.notify(
            f"Max {latest} is out (you have {current}). Settings ({SETTINGS_KEY}) "
            "> Maintenance > Update installs it.",
            title="Update available",
            timeout=UPDATE_NOTICE_SECONDS,
        )

    def update_and_quit(self) -> None:
        """Close the dashboard; `max dashboard` then updates Max (cli_update)."""
        self.exit(UPDATE_RESULT)

    def _point_out_removed_settings(self) -> None:
        from max_cli.common.settings_file import removed_settings_in_file

        removed = removed_settings_in_file()
        if removed:
            self.notify(
                f"~/.max_config.env sets {', '.join(removed)}, which Max no longer "
                f"uses. Settings ({SETTINGS_KEY}) > Maintenance removes them.",
                severity="warning",
                timeout=REMOVED_SETTINGS_NOTICE_SECONDS,
            )

    def _keep_queue_running(self) -> None:
        """Start the background worker when tasks wait and no process runs
        them: "Queue for later", the AI page's jobs, tasks left from earlier.

        The worker is a process of its own at low priority, never a thread
        of the dashboard: FFmpeg there took the processor from the pages,
        and with 36 videos queued the dashboard barely moved. A worker that
        exits at once (a broken install) is started again only after
        WORKER_RESTART_SECONDS.
        """
        from max_cli.core.engines.background_worker import start_background_worker
        from max_cli.core.engines.task_manager import get_task_manager

        started = self._worker_started_at
        if started is not None and time.monotonic() - started < WORKER_RESTART_SECONDS:
            return
        if not get_task_manager().get_pending():
            return
        if start_background_worker():
            self._worker_started_at = time.monotonic()

    # --- navigation ----------------------------------------------------------

    def navigate(self, section_id: str, remember: bool = True) -> None:
        """Show a page, mark it in the sidebar and remember it for next time."""
        if section_id == self._current:
            return
        if remember and self._current:
            self._back.append(self._current)
            del self._back[:-BACK_HISTORY_LIMIT]
        self._current = section_id
        self.query_one(Sidebar).set_active(section_id)
        self._show_panel(section_id)
        save_pref(PREF_LAST_PAGE, section_id)
        if section_id == "activity":
            self._history_seen = datetime.now().isoformat()

    def action_goto(self, section_id: str) -> None:
        self.navigate(section_id)

    def open_action(
        self, action_id: str, values: Optional[dict[str, Any]] = None
    ) -> None:
        """Show an action on its page, its form ready to fill (Ctrl+P) or
        filled with `values` (Ctrl+Y)."""
        group, _, name = action_id.partition(".")
        page_id = GROUP_PAGES[group]
        self.navigate(page_id)
        page = self.query_one(f"#{page_id}-panel")
        if isinstance(page, ToolPage):
            page.show_action(name, focus=True, **(values or {}))
        elif isinstance(page, ExtrasPanel):
            page.show_action(name, **(values or {}))
        elif isinstance(page, DownloadPanel) and values:
            page.check_link(str(values.get("url", "")))

    # --- work keys -----------------------------------------------------------

    def on_action_form_submitted(self, message: ActionForm.Submitted) -> None:
        self._last_form = (message.action.id, message.values)

    def on_action_form_finished(self, message: ActionForm.Finished) -> None:
        if message.result.output_files:
            self._last_result = message.result.output_files[0]

    async def action_on_page(self, action: str) -> None:
        """Run a page's own action, wherever the focus is."""
        page = self.query_one(f"#{self._current}-panel")
        if hasattr(page, f"action_{action}"):
            await self.run_action(action, page)

    def action_refill_last(self) -> None:
        if self._last_form is None:
            self.notify("Nothing to fill in yet: run an action first.")
            return
        action_id, values = self._last_form
        self.open_action(
            action_id, {k: v for k, v in values.items() if v not in (None, "")}
        )

    def action_open_result(self) -> None:
        from max_cli.common.utils import open_in_file_manager

        if self._current == "download":
            self.query_one(DownloadPanel).action_open_folder()
            return
        if self._last_result is None or not self._last_result.parent.is_dir():
            self.notify("No result to open yet: run an action first.")
            return
        open_in_file_manager(self._last_result)

    def action_ask(self) -> None:
        self.navigate("ai")
        self.query_one(AIPanel).focus_input()

    def action_stop_or_hint(self) -> None:
        """Ctrl+C with nothing to copy or clear: stop the AI request on its
        page, else say which key quits."""
        if self._current != "ai" or not self.query_one(AIPanel).stop_request():
            self.action_help_quit()

    def action_previous_page(self) -> None:
        if self._back:
            self.navigate(self._back.pop(), remember=False)

    def action_focus_sidebar(self) -> None:
        self.query_one(Sidebar).focus_nav()

    def action_toggle_jobs(self) -> None:
        self.query_one(JobsDrawer).toggle()

    def on_jobs_drawer_show(self, message: JobsDrawer.Show) -> None:
        self.query_one(JobsDrawer).show_jobs()

    def action_help(self) -> None:
        from max_cli.interface.tui.widgets.dialogs import HelpScreen

        rows: list[tuple[str, str]] = [("", "Pages")]
        rows += [(SECTION_KEYS[sid], label) for sid, _icon, label in SECTIONS]
        rows += [("", "Everywhere"), *GLOBAL_KEYS]
        rows += [("", "In a form"), *FORM_KEYS]
        self.push_screen(HelpScreen(rows))

    def _narrow(self) -> bool:
        return self.size.width < AUTO_COMPACT_COLUMNS

    def _apply_compact(self) -> None:
        sidebar = self.query_one(Sidebar)
        if self._narrow():
            sidebar.set_compact(True, can_expand=False)
        else:
            sidebar.set_compact(self._user_compact)

    def on_resize(self, event: events.Resize) -> None:
        if hasattr(self, "_user_compact"):
            self._apply_compact()

    # --- badges --------------------------------------------------------------

    def on_download_panel_running_changed(
        self, message: DownloadPanel.RunningChanged
    ) -> None:
        self.query_one(Sidebar).set_badge("download", Badge("running", message.running))

    def _refresh_badges(self) -> None:
        sidebars = self.query(Sidebar)
        if not sidebars:
            return  # shutting down
        sidebar = sidebars.first()
        self._announce_ended_jobs()
        self._keep_queue_running()
        # One badge for Activity: new failures matter more than a queue.
        failures = 0 if self._current == "activity" else self._new_failures()
        if failures:
            sidebar.set_badge("activity", Badge("failed", failures))
        else:
            sidebar.set_badge("activity", Badge("waiting", self._waiting_tasks()))

    def _announce_ended_jobs(self) -> None:
        """A notice for each queued job that finished or failed since the
        last check, so work queued from the AI page or the CLI doesn't end
        unseen."""
        from max_cli.core.engines.task_manager import get_task_manager

        manager = get_task_manager()
        manager.try_refresh()
        active = {task.id for task in manager.get_all() if task.is_active}
        for task_id in self._watched_jobs - active:
            task = manager.get(task_id)
            status = getattr(getattr(task, "status", None), "value", "")
            if task is None or status not in ENDED_JOB_NOTICES:
                continue
            title, severity = ENDED_JOB_NOTICES[status]
            detail = task.error[:JOB_ERROR_SHOWN] if status == "failed" else ""
            # Plain text: a title like "Song [live]" is not markup.
            self.notify(
                f"{task.title}{f': {detail}' if detail else ''}",
                title=title,
                severity=severity,
                markup=False,
            )
        self._watched_jobs = active

    @staticmethod
    def _waiting_tasks() -> int:
        from max_cli.core.engines.task_manager import get_task_manager

        manager = get_task_manager()
        manager.try_refresh()  # busy store: count what was read last time
        stats = manager.get_stats()
        return int(stats.get("pending", 0)) + int(stats.get("running", 0))

    def _new_failures(self) -> int:
        from max_cli.common.activity_log import ActivityLog

        failed = ActivityLog().get_entries(
            status_filter="failed", date_from=self._history_seen
        )
        return len(failed)

    def _show_panel(self, section_id: str) -> None:
        for known_id, _icon, _label in SECTIONS:
            self.query_one(f"#{known_id}-panel").display = False
        target_id = f"{section_id}-panel"
        try:
            target = self.query_one(f"#{target_id}")
            target.display = True
        except Exception:
            self.query_one("#home-panel").display = True

    def _refreshable_panels(self) -> list[Widget]:
        """Panels with live data, in refresh order.

        Empty once the app starts shutting down and its widgets are gone; the
        2-second refresh timer can still fire then.

        query_one, not query: query matches the selector against every
        widget of every page (about 90 ms with a long queue), query_one
        finds an id at once.
        """
        panels = []
        for panel_id in REFRESHABLE_PANEL_IDS:
            try:
                panels.append(self.query_one(panel_id))
            except NoMatches:
                continue
        return panels

    def _refresh_active_panel(self) -> None:
        for panel in self._refreshable_panels():
            if panel.display:
                if hasattr(panel, "refresh_data"):
                    panel.refresh_data()
                break

    def action_toggle_sidebar(self) -> None:
        if self._narrow():
            return  # names don't fit; the button says so
        self._user_compact = not self._user_compact
        save_pref(PREF_SIDEBAR_OPEN, not self._user_compact)
        self._apply_compact()

    def on_sidebar_toggle_requested(self, message: Sidebar.ToggleRequested) -> None:
        self.action_toggle_sidebar()

    def action_refresh(self) -> None:
        for panel in self._refreshable_panels():
            if hasattr(panel, "refresh_data"):
                panel.refresh_data()

    def on_sidebar_section_selected(self, message: Sidebar.SectionSelected) -> None:
        self.navigate(message.section_id)

    def on_open_file(self, message: OpenFile) -> None:
        """A page hands a file to the page made for its kind."""
        page = self.query_one(f"#{message.page_id}-panel", ToolPage)
        self.navigate(message.page_id)
        page.open_file(message.path)

    def on_run_again(self, message: RunAgain) -> None:
        self.open_action(message.action_id, message.values)
        self.notify("Filled in as it ran before. Check it, then press Run (Ctrl+R).")

    def on_ask_ai(self, message: AskAI) -> None:
        """Home's ask bar: open the AI page with the request."""
        self.navigate("ai")
        self.query_one(AIPanel).ask_from(message.text)

    def on_open_page(self, message: OpenPage) -> None:
        self.navigate(message.section_id)
        if message.tab and message.section_id == "activity":
            self.query_one(ActivityPanel).show_tab(message.tab)
