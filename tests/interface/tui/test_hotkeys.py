"""The dashboard's work keys: clear a field, run, browse, repeat, open."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from textual.widgets import Input

from max_cli.core.operations.result import ActionResult
from max_cli.interface.tui.app import MaxDashboardApp
from max_cli.interface.tui.widgets.ai_panel import AIPanel
from max_cli.interface.tui.widgets.download_panel import DownloadPanel
from max_cli.interface.tui.widgets.path_picker import PathPicker
from max_cli.interface.tui.widgets.tool_page import ToolPage

from .waiting import wait_until

SIZE = (140, 44)
RUN_ACTION = "max_cli.core.catalog.runner.run_action"


async def _pdf_page(app: MaxDashboardApp, pilot) -> ToolPage:
    await pilot.pause()
    app.navigate("pdf")
    page = app.query_one("#pdf-panel", ToolPage)
    await wait_until(pilot, lambda: page.form.query_one("#form-run"))
    return page


async def _typed(page: ToolPage, pilot, text: str) -> Input:
    """The FILE box with `text` in it and nothing selected, as after typing.
    Taking the focus selects a field's text, a moment later."""
    box = page.query_one("#tool-file", Input)
    box.focus()
    await pilot.pause()
    box.value = text
    box.cursor_position = 0
    await pilot.pause()
    return box


@pytest.mark.asyncio
async def test_ctrl_c_clears_and_ctrl_z_brings_back():
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        page = await _pdf_page(app, pilot)
        box = await _typed(page, pilot, "some file.pdf")

        await pilot.press("ctrl+c")
        assert box.value == ""
        await pilot.press("ctrl+z")
        assert box.value == "some file.pdf"


@pytest.mark.asyncio
async def test_ctrl_c_copies_a_selection_first_then_clears():
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        page = await _pdf_page(app, pilot)
        box = await _typed(page, pilot, "some file.pdf")
        box.select_all()

        await pilot.press("ctrl+c")
        assert (box.value, app.clipboard) == ("some file.pdf", "some file.pdf")
        await pilot.press("ctrl+c")
        assert box.value == ""


@pytest.mark.asyncio
async def test_ctrl_z_never_replaces_newer_text():
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        page = await _pdf_page(app, pilot)
        box = await _typed(page, pilot, "old.pdf")
        await pilot.press("ctrl+c", "n")
        await pilot.press("ctrl+z")
        assert box.value == "n"


@pytest.mark.asyncio
async def test_ctrl_c_stops_the_ai_only_when_the_field_is_empty():
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await pilot.press("ctrl+l")
        await pilot.pause()
        panel = app.query_one(AIPanel)
        box = panel.query_one("#ai-input", Input)
        assert app.focused is box
        agent = MagicMock()
        panel._agent, panel._busy = agent, True
        box.value = "next request"
        box.cursor_position = 0

        await pilot.press("ctrl+c")
        assert box.value == ""
        agent.stop.assert_not_called()
        await pilot.press("ctrl+c")
        agent.stop.assert_called_once()
        assert app.is_running


@pytest.mark.asyncio
async def test_run_repeat_and_open_the_result(tmp_path):
    source, made = tmp_path / "in.pdf", tmp_path / "out.pdf"
    source.write_bytes(b"x")
    result = ActionResult(True, "Done", [made])
    app = MaxDashboardApp()
    with patch(RUN_ACTION, return_value=result) as run_action:
        async with app.run_test(size=SIZE) as pilot:
            page = await _pdf_page(app, pilot)
            page.open_file(source)
            page.show_action("lock")
            await wait_until(
                pilot,
                lambda: page.form.action.name == "lock"
                and page.form.query_one("#field-password", Input),
            )
            await wait_until(pilot, lambda: page.form.values()["target"] == str(source))
            page.form.set_value("password", "hunter2")

            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app._last_result == made)
            page.show_action("compress")
            app.navigate("home")
            await pilot.pause()

            await pilot.press("ctrl+y")
            assert await wait_until(
                pilot,
                lambda: page.form.action.name == "lock"
                and page.form.values()["target"] == str(source),
            )
            assert page.form.values()["password"] == ""
            assert app._current == "pdf"
            assert run_action.call_count == 1

            with patch("max_cli.common.utils.open_in_file_manager") as opened:
                await pilot.press("ctrl+g")
            opened.assert_called_once_with(made)


@pytest.mark.asyncio
async def test_page_keys_work_from_the_sidebar():
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        page = await _pdf_page(app, pilot)
        app.action_focus_sidebar()
        await pilot.pause()
        first = page.action.name

        await pilot.press("ctrl+n")
        assert page.action.name != first
        await pilot.press("ctrl+o")
        assert await wait_until(pilot, lambda: isinstance(app.screen, PathPicker))


@pytest.mark.asyncio
async def test_a_second_ctrl_r_does_not_run_twice(tmp_path):
    source = tmp_path / "in.pdf"
    source.write_bytes(b"x")
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        page = await _pdf_page(app, pilot)
        page.open_file(Path(source))
        await pilot.pause()
        with patch.object(type(page.form), "_run") as run:
            await pilot.press("ctrl+r", "ctrl+r")
            await wait_until(pilot, lambda: run.called)
        assert run.call_count == 1


@pytest.mark.asyncio
async def test_download_page_keys_and_a_quoted_folder(tmp_path):
    app = MaxDashboardApp()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.navigate("download")
        panel = app.query_one(DownloadPanel)
        await pilot.pause()
        panel.query_one("#dl-output", Input).value = f'"{tmp_path}"'
        with patch.object(DownloadPanel, "_validated", return_value=None) as checked:
            await pilot.press("ctrl+r")
            await wait_until(pilot, lambda: checked.call_count == 1)
            await pilot.press("ctrl+t")
            assert await wait_until(pilot, lambda: checked.call_count == 2)
        with patch("max_cli.common.utils.open_in_file_manager") as opened:
            await pilot.press("ctrl+g")
        opened.assert_called_once_with(tmp_path)
        assert panel._values_for("https://youtu.be/x")["output"] == str(tmp_path)
