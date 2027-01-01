"""Messages any dashboard page can post to the app."""

from pathlib import Path
from typing import Any

from textual.message import Message


class OpenPage(Message):
    """Ask the app to show a page, e.g. from a quick-launch or tool button."""

    def __init__(self, section_id: str, tab: str = "") -> None:
        super().__init__()
        self.section_id = section_id
        self.tab = tab  # a page with tabs (Activity) opens this one


class AskAI(Message):
    """Ask the app to show the AI page and send it `text` (Home's ask bar)."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text


class OpenFile(Message):
    """Ask the app to show a command-group page with `path` picked there."""

    def __init__(self, page_id: str, path: Path) -> None:
        super().__init__()
        self.page_id = page_id
        self.path = path


class RunAgain(Message):
    """Ask the app to show an action's form filled with an earlier run's
    values (History's Run again)."""

    def __init__(self, action_id: str, values: dict[str, Any]) -> None:
        super().__init__()
        self.action_id = action_id
        self.values = values
