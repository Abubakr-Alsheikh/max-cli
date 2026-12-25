"""Paths as people paste them. Explorer's "Copy as path" (Ctrl+Shift+C) and
files dropped on a terminal come wrapped in quotes."""

from pathlib import Path

QUOTES = "\"'"


def unquoted(text: str) -> str:
    """The text without outer spaces and one pair of matching quotes around it."""
    text = text.strip()
    if len(text) > 2 and text[0] == text[-1] and text[0] in QUOTES:
        return text[1:-1].strip()
    return text


def typed_path(text: str) -> Path:
    """A path typed or pasted by the user: quotes dropped, `~` expanded."""
    return Path(unquoted(text)).expanduser()
