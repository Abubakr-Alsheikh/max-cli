"""The HTTP side of `max serve`, on Python's own web server.

Uploads are the raw body of a PUT, streamed to disk. Every request passes
`_guard`: Host, Origin, and a session for all but the page's own files and
pairing. Changing that order opens the page to other websites.
"""

import json
import logging
import re
import socket
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import IO, Any, Callable, Optional
from urllib.parse import parse_qs, quote, urlsplit

from max_cli.common.exceptions import MaxError, ResourceNotFoundError, ValidationError
from max_cli.interface.web import forms, workspace
from max_cli.interface.web.jobs import CHUNK_BYTES, MAX_FILES, Job, Jobs
from max_cli.interface.web.security import SECURITY_HEADERS, Access, AccessDenied
from max_cli.interface.web.tls import BROWSER_LEFT

logger = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
LOOPBACK_NAMES = (LOOPBACK, "localhost")
DEFAULT_PORT = 8710
DEFAULT_MAX_UPLOAD = "4GB"
MAX_CONNECTIONS = 64
# One device can't take every place. A browser opens about six.
MAX_PER_CLIENT = 16
SOCKET_TIMEOUT_SECONDS = 60
# How long a connection may take to show it's let in. The socket's own timeout
# starts again with each byte, so a slow drip would hold its place for good.
ENTRY_SECONDS = 60
MAX_JSON_BYTES = 256 * 1024
# A refused request's body is read up to this size before the answer. For a
# longer one the answer goes first; the rest is thrown away for LINGER_SECONDS,
# because closing at once can lose the answer on its way.
DRAIN_BYTES = 1024 * 1024
LINGER_SECONDS = 5
CLEAN_EVERY_SECONDS = 60 * 60
# One range, as players ask for: "bytes=0-1", "bytes=500-" or "bytes=-500".
RANGE = re.compile(r"bytes=([0-9]{0,15})-([0-9]{0,15})")
BODY_LENGTH = re.compile(r"[0-9]{1,15}")
UPLOAD_KEY = re.compile(r"[A-Za-z0-9]{16,64}")

STATIC_FOLDER = Path(__file__).parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
# The types a browser may show in the page. Everything else downloads.
SHOWN_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
}
DOWNLOAD_TYPE = "application/octet-stream"

JOB = r"/api/jobs/(?P<job_id>[A-Za-z0-9_-]{22})"
ROUTES = (
    ("POST", re.compile(r"/api/pair"), "pair"),
    ("GET", re.compile(r"/api/actions"), "actions"),
    ("POST", re.compile(r"/api/jobs"), "create_job"),
    ("GET", re.compile(JOB), "show_job"),
    ("DELETE", re.compile(JOB), "delete_job"),
    ("PUT", re.compile(JOB + r"/files"), "add_file"),
    ("DELETE", re.compile(JOB + r"/files/(?P<number>[0-9]{1,4})"), "remove_file"),
    (
        "DELETE",
        re.compile(JOB + r"/uploads/(?P<key>[A-Za-z0-9]{16,64})"),
        "drop_upload",
    ),
    ("POST", re.compile(JOB + r"/run"), "run_job"),
    ("POST", re.compile(JOB + r"/stop"), "stop_job"),
    ("GET", re.compile(JOB + r"/results/(?P<number>[0-9]{1,4})"), "send_result"),
)


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, reuse lets another program take over a port in use.
    allow_reuse_address = sys.platform != "win32"

    def __init__(
        self,
        port: int,
        max_upload: int,
        address: str = LOOPBACK,
        tls: Optional[ssl.SSLContext] = None,
        name: str = "",
    ) -> None:
        """`tls` turns on HTTPS, and `name` is the name in its certificate."""
        self._tls = tls
        self.scheme = "https" if tls else "http"
        self.shown_host = name or address
        self.max_upload = max_upload
        self.address = address
        # Called with the address of each browser that gets in.
        self.on_pair: Callable[[str], None] = lambda client: None
        self._connections: dict[Any, str] = {}  # each open socket's client
        self._connections_lock = threading.Lock()
        self._entry_ends: dict[Any, float] = {}  # sockets not let in yet
        self._next_clean = time.monotonic() + CLEAN_EVERY_SECONDS
        super().__init__((address, port), Handler)
        hosts: tuple[str, ...] = (address,) if self.on_network else LOOPBACK_NAMES
        if name:
            hosts += (name,)
        self.access = Access(self.server_port, hosts, self.scheme)
        self.jobs = Jobs()

    @property
    def on_network(self) -> bool:
        return self.address != LOOPBACK

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        # HTTPServer's own version looks up this computer's name, which can
        # take seconds.
        TCPServer.server_bind(self)
        self.server_name = self.address
        self.server_port = self.socket.getsockname()[1]

    def link(self) -> str:
        """A link that lets one browser in. The one before stops working."""
        host = f"{self.shown_host}:{self.server_port}"
        return f"{self.scheme}://{host}/#code={self.access.new_code()}"

    def get_request(self) -> tuple[Any, Any]:
        connection, client_address = super().get_request()
        if self._tls is not None:
            # The handshake waits for the browser, so it's left to the
            # connection's own thread (Handler.setup).
            connection = self._tls.wrap_socket(
                connection, server_side=True, do_handshake_on_connect=False
            )
        return connection, client_address

    def process_request(self, request: Any, client_address: Any) -> None:
        client = client_address[0]
        with self._connections_lock:
            clients = list(self._connections.values())
            full = (
                len(clients) >= MAX_CONNECTIONS
                or clients.count(client) >= MAX_PER_CLIENT
            )
            if not full:
                self._connections[request] = client
                self._entry_ends[request] = time.monotonic() + ENTRY_SECONDS
        if full:
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._connections_lock:
                self._connections.pop(request, None)
                self._entry_ends.pop(request, None)

    def expect_entry(self, connection: Any) -> None:
        with self._connections_lock:
            self._entry_ends[connection] = time.monotonic() + ENTRY_SECONDS

    def let_in(self, connection: Any) -> None:
        with self._connections_lock:
            self._entry_ends.pop(connection, None)

    def _end_slow_entries(self) -> None:
        now = time.monotonic()
        with self._connections_lock:
            slow = [link for link, ends in self._entry_ends.items() if ends < now]
            for connection in slow:
                del self._entry_ends[connection]
        for connection in slow:
            _cut(connection)

    def service_actions(self) -> None:
        self._end_slow_entries()
        if time.monotonic() < self._next_clean:
            return
        self._next_clean = time.monotonic() + CLEAN_EVERY_SECONDS
        threading.Thread(target=self.jobs.remove_old, daemon=True).start()

    def handle_error(self, request: Any, client_address: Any) -> None:
        logger.debug("A connection ended early", exc_info=True)

    def close(self) -> None:
        self.server_close()
        with self._connections_lock:
            connections = list(self._connections)
        for connection in connections:
            _cut(connection)
        self.jobs.close()


def _cut(connection: Any) -> None:
    try:
        connection.shutdown(socket.SHUT_RDWR)
        # Windows wakes a thread waiting on the socket only when the socket
        # itself is closed. macOS can lose the shutdown's wake-up when it is:
        # the thread then waited out its timeout.
        if sys.platform == "win32":
            socket.close(connection.detach())
    except OSError:
        logger.debug("A connection had ended already")


class Handler(BaseHTTPRequestHandler):
    server: WebServer
    protocol_version = "HTTP/1.1"
    timeout = SOCKET_TIMEOUT_SECONDS

    def setup(self) -> None:
        super().setup()
        if isinstance(self.connection, ssl.SSLSocket):
            self.connection.do_handshake()

    def do_GET(self) -> None:
        self._answer()

    def do_POST(self) -> None:
        self._answer()

    def do_PUT(self) -> None:
        self._answer()

    def do_DELETE(self) -> None:
        self._answer()

    def version_string(self) -> str:
        return "Max"

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug(format, *args)

    # --- each request ---------------------------------------------------------

    def _answer(self) -> None:
        self._body_left = 0
        self._started = False  # headers sent: too late for an error answer
        try:
            self._body_left = self._body_length()
            path = self._path()
            self._guard(path)
            if path != "/api/pair":  # anyone may send that one's body
                self.server.let_in(self.connection)
            if self.command == "GET" and path in STATIC_FILES:
                self._send_static(path)
                return
            action, values = _route(self.command, path)
            getattr(self, action)(**values)
        except AccessDenied as e:
            self._fail(e.status, str(e))
        except ResourceNotFoundError as e:
            self._fail(404, str(e))
        except MaxError as e:
            self._fail(400, str(e))
        except BROWSER_LEFT:
            self.close_connection = True
        except Exception:  # the edge of the server: the browser gets no details
            # %r: a path may hold codes that a terminal obeys.
            logger.exception("%r %r failed", self.command, self.path)
            self._fail(500, "Something went wrong in Max. The terminal says more.")
        finally:
            self.server.expect_entry(self.connection)  # the next request

    def _path(self) -> str:
        try:
            return urlsplit(self.path).path
        except ValueError:
            raise ValidationError("The address isn't right.") from None

    def _guard(self, path: str) -> None:
        access = self.server.access
        host = access.check_host(self.headers.get_all("Host") or [])
        if self.command == "GET" and path in STATIC_FILES:
            return  # the page itself holds nothing private
        access.check_origin(self.headers, host, changes=self.command != "GET")
        if path != "/api/pair":
            access.check_session(self.headers.get("Cookie"))

    def _body_length(self) -> int:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ValidationError("Send the file with a Content-Length.")
        lengths = self.headers.get_all("Content-Length") or ["0"]
        if len(lengths) != 1 or not BODY_LENGTH.fullmatch(lengths[0]):
            self.close_connection = True
            raise ValidationError("The request's length is missing or wrong.")
        return int(lengths[0])

    def _json(self) -> dict[str, Any]:
        if self._body_left > MAX_JSON_BYTES:
            raise ValidationError("The request is too long.")
        body = self.rfile.read(self._body_left)
        self._body_left = 0
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except (ValueError, RecursionError):  # not UTF-8, not JSON, a huge number
            raise ValidationError("The request isn't JSON.") from None
        if not isinstance(data, dict):
            raise ValidationError("The request isn't a JSON object.")
        return data

    def _headers(
        self, status: int, content_type: str, length: int, **extra: str
    ) -> None:
        self._started = True
        if self._body_left:  # it would pass for the next request
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        for name, value in extra.items():
            self.send_header(name.replace("_", "-"), value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _reply(self, data: dict[str, Any], status: int = 200, **extra: str) -> None:
        body = json.dumps(data).encode("utf-8")
        self._headers(status, "application/json", len(body), **extra)
        self.wfile.write(body)

    def _fail(self, status: int, message: str) -> None:
        if self._started:
            self.close_connection = True
            return
        long = self._body_left > DRAIN_BYTES
        if long:
            self.close_connection = True
        elif self._body_left:
            self.rfile.read(self._body_left)
            self._body_left = 0
        self._reply({"error": message}, status)
        if long:
            self._linger()

    def _linger(self) -> None:
        self.wfile.flush()
        ends = time.monotonic() + LINGER_SECONDS
        try:
            self.connection.shutdown(socket.SHUT_WR)
            while time.monotonic() < ends and self.rfile.read1(CHUNK_BYTES):
                continue
        except (OSError, socket.timeout):
            logger.debug("The browser closed a refused upload")

    def _send_static(self, path: str) -> None:
        name, content_type = STATIC_FILES[path]
        body = (STATIC_FOLDER / name).read_bytes()
        self._headers(200, content_type, len(body))
        self.wfile.write(body)

    # --- routes ---------------------------------------------------------------

    def pair(self) -> None:
        cookie = self.server.access.pair(str(self._json().get("code", "")))
        self._reply({"ok": True}, Set_Cookie=cookie)
        self.server.on_pair(self.client_address[0])

    def actions(self) -> None:
        self._reply(
            {
                "actions": [forms.describe(action) for action in forms.web_actions()],
                "on_network": self.server.on_network,
                "max_upload": self.server.max_upload,
                "max_files": MAX_FILES,
                "suffixes": workspace.accepted_suffixes(),
            }
        )

    def create_job(self) -> None:
        self._json()
        self._reply_job(self.server.jobs.create(), 201)

    def show_job(self, job_id: str) -> None:
        self._reply_job(self._job(job_id))

    def delete_job(self, job_id: str) -> None:
        self.server.jobs.remove(self._job(job_id))
        self._reply({"ok": True})

    def add_file(self, job_id: str) -> None:
        job = self._job(job_id)
        query = parse_qs(urlsplit(self.path).query)
        names, key = query.get("name", []), query.get("key", [""])[0]
        start = query.get("from", ["0"])[0]
        size = self._body_left
        if len(names) != 1:
            raise ValidationError("The file has no name.")
        if not size:
            raise ValidationError("This file is empty.")
        if (key and not UPLOAD_KEY.fullmatch(key)) or not BODY_LENGTH.fullmatch(start):
            raise ValidationError("The upload isn't marked right.")
        if int(start) + size > self.server.max_upload:
            raise ValidationError(
                "This file is over the limit. max serve --max-upload changes it."
            )
        body = _Body(self.rfile, self._count_read)
        number = self.server.jobs.add_file(job, names[0], size, body, key, int(start))
        upload = job.uploads[number]
        self._reply(
            {
                "number": number,
                "name": upload.path.name,
                "kind": upload.kind,
                "size": upload.size,
            },
            201,
        )

    def _count_read(self, count: int) -> None:
        self._body_left -= count

    def drop_upload(self, job_id: str, key: str) -> None:
        self.server.jobs.drop_upload(self._job(job_id), key)
        self._reply({"ok": True})

    def remove_file(self, job_id: str, number: str) -> None:
        self.server.jobs.remove_file(self._job(job_id), int(number))
        self._reply({"ok": True})

    def run_job(self, job_id: str) -> None:
        job = self._job(job_id)
        data = self._json()
        values, files = data.get("values", {}), data.get("files", [])
        if not isinstance(values, dict) or not isinstance(files, list):
            raise ValidationError("The form isn't filled in right.")
        if not all(type(number) is int for number in files):
            raise ValidationError("The form isn't filled in right.")
        self.server.jobs.start(job, str(data.get("action", "")), values, files)
        self._reply_job(job, 202)

    def stop_job(self, job_id: str) -> None:
        self._json()
        job = self._job(job_id)
        self.server.jobs.stop(job)
        self._reply_job(job)

    def _reply_job(self, job: Job, status: int = 200) -> None:
        self._reply({**job.to_dict(), "ahead": self.server.jobs.ahead(job)}, status)

    def send_result(self, job_id: str, number: str) -> None:
        results = self._job(job_id).results
        if int(number) >= len(results):
            raise ResourceNotFoundError("This result is gone.")
        path = results[int(number)].path
        shown = SHOWN_TYPES.get(path.suffix.lower())
        view = "view" in parse_qs(urlsplit(self.path).query) and shown is not None
        try:
            source = path.open("rb")
        except OSError:
            raise ResourceNotFoundError("This result is gone.") from None
        with source:
            place = "inline" if view else "attachment"
            size = path.stat().st_size
            headers = {
                "Accept_Ranges": "bytes",
                "Content_Disposition": f"{place}; filename*=UTF-8''{quote(path.name)}",
            }
            status, first, length = 200, 0, size
            wanted = _range(self.headers.get("Range"), size)
            if wanted is not None:
                first, length = wanted
                status = 206 if length else 416
                last = f"{first}-{first + length - 1}" if length else "*"
                headers["Content_Range"] = f"bytes {last}/{size}"
            self._headers(
                status, shown if view and shown else DOWNLOAD_TYPE, length, **headers
            )
            source.seek(first)
            try:
                self._copy(source, length)
            finally:
                source.close()  # Windows keeps an open file from being deleted
                self.server.jobs.clean_leftovers()

    def _copy(self, source: IO[bytes], length: int) -> None:
        while length:
            chunk = source.read(min(length, CHUNK_BYTES))
            if not chunk:
                raise ConnectionError("The file got shorter while it was sent.")
            self.wfile.write(chunk)
            length -= len(chunk)

    def _job(self, job_id: str) -> Job:
        return self.server.jobs.get(job_id)


class _Body:
    """The request's body as a file. Counts what's read, so a refused upload
    knows how much is left on the connection."""

    def __init__(self, source: Any, on_read: Callable[[int], None]) -> None:
        self._source = source
        self._on_read = on_read

    def read(self, size: int = -1) -> bytes:
        chunk: bytes = self._source.read(size)
        self._on_read(len(chunk))
        return chunk


def _range(header: Optional[str], size: int) -> Optional[tuple[int, int]]:
    """The first byte and the length a Range header asks for. A length of 0
    when the file doesn't reach that far; None to send the whole file."""
    match = RANGE.fullmatch(header or "")
    if not match or match.groups() == ("", ""):
        return None
    start, end = match.groups()
    if not start:
        length = min(int(end), size)
        return size - length, length
    first, last = int(start), min(int(end or size), size - 1)
    if end and int(end) < first:
        return None
    return first, max(0, last - first + 1)


def _route(method: str, path: str) -> tuple[str, dict[str, Any]]:
    for route_method, pattern, name in ROUTES:
        match = pattern.fullmatch(path)
        if match and method == route_method:
            return name, match.groupdict()
    raise ResourceNotFoundError("Nothing here.")


def open_server(
    port: Optional[int],
    max_upload: int,
    address: str = LOOPBACK,
    tls: Optional[ssl.SSLContext] = None,
    name: str = "",
) -> WebServer:
    """A server on `port`. With None: the usual port, or any free one when
    another program has it. Raises OSError for a chosen port in use."""
    if port is not None:
        return WebServer(port, max_upload, address, tls, name)
    try:
        return WebServer(DEFAULT_PORT, max_upload, address, tls, name)
    except OSError:
        return WebServer(0, max_upload, address, tls, name)
