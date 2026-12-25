"""`max serve`: Max's image and PDF tools as a page in the browser."""

import sys
import threading
import webbrowser
from typing import TYPE_CHECKING, Optional

import typer

from max_cli.common.logger import console, log_error

if TYPE_CHECKING:
    from max_cli.interface.web.server import WebServer

app = typer.Typer(
    help="Use the image and PDF tools in your browser.",
    invoke_without_command=True,
)

WAIT_SECONDS = 1  # how often the wait wakes up, so Ctrl+C works on Windows


@app.callback()
def serve(
    ctx: typer.Context,
    port: Optional[int] = typer.Option(
        None,
        "--port",
        "-p",
        min=1,
        max=65535,
        help="Port to use. Default: 8710, or a free one when it's taken.",
    ),
    no_open: bool = typer.Option(
        False, "--no-open", help="Print the link without opening the browser."
    ),
    max_upload: str = typer.Option(
        "4GB", "--max-upload", help="Largest file the page takes, e.g. 500MB."
    ),
) -> None:
    """Open Max's image and PDF tools as a page in your browser.

    Only this computer can reach the page. Max works on copies, and deletes
    them when you stop it with Ctrl+C.
    """
    if ctx.invoked_subcommand is not None:
        return
    from max_cli.common.utils import parse_size
    from max_cli.interface.web.server import open_server

    try:
        server = open_server(port, parse_size(max_upload))
    except ValueError as e:
        log_error(str(e))
        raise typer.Exit(1) from None
    except OSError as e:
        log_error(f"Can't use port {port}: {e.strerror or e}. Try another --port.")
        raise typer.Exit(1) from None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _run(server, thread, open_browser=not no_open)
    except KeyboardInterrupt:
        pass  # Ctrl+C is how you stop it
    finally:
        console.print("\nStopping, and deleting the page's copies...")
        server.shutdown()
        server.close()


def _run(server: "WebServer", thread: threading.Thread, open_browser: bool) -> None:
    """Show the link, and a new one on Enter. Returns, or raises
    KeyboardInterrupt, when it's time to stop."""
    link = server.link()
    _show(link)
    if open_browser:
        webbrowser.open(link)
    console.print("[dim]Enter: a new link. Ctrl+C: stop.[/dim]")
    if _has_keyboard():
        while True:
            try:
                input()
            except EOFError:
                # Windows can report Ctrl+C at a prompt this way.
                return
            _show(server.link())
    while thread.is_alive():
        thread.join(WAIT_SECONDS)


def _has_keyboard() -> bool:
    """True when someone can type here. Windows also calls its null device a
    terminal, and a server started without a keyboard must keep running."""
    if not sys.stdin.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt

    handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
    mode = ctypes.c_ulong()
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def _show(link: str) -> None:
    console.print("\nOpen this link. It works once, for 10 minutes:")
    console.print(link, markup=False, highlight=False, soft_wrap=True, style="cyan")
