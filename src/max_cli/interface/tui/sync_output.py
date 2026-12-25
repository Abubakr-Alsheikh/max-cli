"""Whole-frame drawing on Windows, so the dashboard doesn't flicker.

A terminal with synchronized output (DEC mode 2026) holds a frame back until
all of it has arrived. Textual sends the frame markers once the terminal says
it knows the mode, but only its Linux driver asks (seen in Textual 8.2). On
Windows a repaint then showed half-drawn. Windows Terminal answers the same
question; an older console ignores it, and the dashboard draws as before.
"""

import sys

from textual.driver import Driver

ASK_SYNCHRONIZED_OUTPUT = "\x1b[?2026$p"


def with_synchronized_output(driver_class: type[Driver]) -> type[Driver]:
    """Textual's Windows driver, asking for synchronized output. Any other
    driver (Linux, web, one set with TEXTUAL_DRIVER) comes back unchanged."""
    if sys.platform != "win32":
        return driver_class
    # Importable on Windows only: it loads the console API.
    from textual.drivers.windows_driver import WindowsDriver

    if driver_class is not WindowsDriver:
        return driver_class

    class SynchronizedWindowsDriver(WindowsDriver):
        def start_application_mode(self) -> None:
            super().start_application_mode()
            self.write(ASK_SYNCHRONIZED_OUTPUT)
            self.flush()

    return SynchronizedWindowsDriver
