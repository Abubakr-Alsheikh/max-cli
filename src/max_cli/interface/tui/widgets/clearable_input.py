"""The dashboard's text field: Ctrl+C clears it, Ctrl+Z brings the text back."""

from textual.actions import SkipAction
from textual.binding import Binding
from textual.widgets import Input
from textual.widgets.input import Selection


class ClearableInput(Input):
    """Textual's Input, where Ctrl+C copies selected text, else clears the field.

    Copying drops the selection, so a second Ctrl+C clears: a field you Tab
    into has all its text selected. An empty field passes the key on, and
    the app stops a running AI request or says how to quit.
    """

    BINDINGS = [Binding("ctrl+z", "restore", "Undo clear", show=False)]

    _cleared_text = ""

    def action_copy(self) -> None:
        if self.selected_text:
            super().action_copy()
            self.selection = Selection.cursor(self.selection.end)
        elif self.value:
            self._cleared_text = self.value
            self.clear()
        else:
            raise SkipAction()

    def action_restore(self) -> None:
        """Only into an empty field, so it never replaces newer text."""
        if self.value or not self._cleared_text:
            raise SkipAction()
        self.value = self._cleared_text
        self.cursor_position = len(self.value)
