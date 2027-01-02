"""`max serve`: Max's file tools as a page in the browser."""

import sys
import threading
import webbrowser
from typing import TYPE_CHECKING, Optional

import typer

from max_cli.common.exceptions import ValidationError
from max_cli.common.logger import console, log_error

if TYPE_CHECKING:
    from max_cli.interface.web.server import WebServer

app = typer.Typer(
    help="Use the video, audio, image and PDF tools in your browser.",
    invoke_without_command=True,
)

NETWORK_WARNING = (
    "[yellow]Your phone and this computer talk over plain HTTP: someone on the same"
    " Wi-Fi could read the files. Use it on networks you trust.[/yellow]"
)
PHONE_HELP = (
    "[dim]The phone can't open it? Put it on the same Wi-Fi, and let Python through"
    " this computer's firewall:\n"
    "https://github.com/Abubakr-Alsheikh/max-cli/blob/main/docs/commands/serve.md"
    "#the-phone-cant-open-the-page[/dim]"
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
    lan: bool = typer.Option(
        False,
        "--lan",
        help="Let your phone in, over the home network. Shows a QR code.",
    ),
    address: str = typer.Option(
        "",
        "--address",
        help="This computer's address to use on the network, when Max picks the"
        " wrong one. Turns on --lan.",
    ),
) -> None:
    """Open Max's video, audio, image and PDF tools as a page in your browser.

    Only this computer can reach the page, unless you add --lan. Max works on
    copies, and deletes them when you stop it with Ctrl+C.
    """
    if ctx.invoked_subcommand is not None:
        return
    from max_cli.common.utils import parse_size
    from max_cli.interface.web.network import lan_address
    from max_cli.interface.web.server import LOOPBACK, open_server

    try:
        host = lan_address(address) if lan or address else LOOPBACK
        server = open_server(port, parse_size(max_upload), host)
    except (ValidationError, ValueError) as e:
        log_error(str(e))
        raise typer.Exit(1) from None
    except OSError as e:
        log_error(f"Can't use port {port}: {e.strerror or e}. Try another --port.")
        raise typer.Exit(1) from None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # On the network the link is for the phone: opening it here uses it up.
        _run(server, thread, open_browser=not (no_open or server.on_network))
    except KeyboardInterrupt:
        pass  # Ctrl+C is how you stop it
    finally:
        console.print("\nStopping, and deleting the page's copies...")
        server.shutdown()
        server.close()


def _run(server: "WebServer", thread: threading.Thread, open_browser: bool) -> None:
    """Show the link, and a new one on Enter. Returns, or raises
    KeyboardInterrupt, when it's time to stop."""
    server.on_pair = _show_connected
    if server.on_network:
        console.print(NETWORK_WARNING, soft_wrap=True)
    link = server.link()
    _show(link, server.on_network)
    if open_browser:
        webbrowser.open(link)
    if server.on_network:
        console.print(PHONE_HELP, highlight=False, soft_wrap=True)
    console.print("[dim]Enter: a new link. Ctrl+C: stop.[/dim]")
    if _has_keyboard():
        while True:
            try:
                input()
            except EOFError:
                # Windows can report Ctrl+C at a prompt this way.
                return
            _show(server.link(), server.on_network)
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


def _show_connected(client: str) -> None:
    console.print(f"[green]Connected:[/green] {client}")


def _show(link: str, on_network: bool) -> None:
    if on_network:
        from max_cli.core.operations import tools

        console.print("\nScan this with your phone's camera:")
        qr = tools.share(link).details["qr"]
        console.print(qr, markup=False, highlight=False, soft_wrap=True)
        console.print("Or open this link. Either works once, for 10 minutes:")
    else:
        console.print("\nOpen this link. It works once, for 10 minutes:")
    console.print(link, markup=False, highlight=False, soft_wrap=True, style="cyan")
