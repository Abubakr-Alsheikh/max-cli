"""Who may use the page.

`max serve` prints a link with a one-time code after the `#`, which a browser
never sends to a server or puts in a Referer. The page trades the code for a
session cookie. Nothing else gets in, on this computer either: any website
open in the browser, and any program, can reach 127.0.0.1.
"""

import hmac
import secrets
import threading
import time
from email.message import Message
from typing import Optional

from max_cli.common.exceptions import MaxError

USUAL_PORTS = {"http": 80, "https": 443}
CODE_BYTES = 16  # 128 bits: can't be guessed
CODE_SECONDS = 10 * 60
SESSION_SECONDS = 12 * 60 * 60
# A form or an image on another site can't add a header, so it can't act here.
REQUEST_HEADER = "X-Max-Request"
OWN_SITE = frozenset({"same-origin", "none"})  # none: typed into the address bar

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "img-src 'self'; media-src 'self'; connect-src 'self'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class AccessDenied(MaxError):
    """The request may not go on. `status` is the HTTP code."""

    def __init__(self, message: str, status: int = 403) -> None:
        super().__init__(message)
        self.status = status


class Access:
    """The one-time code, the open sessions, and the checks on each request."""

    def __init__(self, port: int, hosts: tuple[str, ...], scheme: str = "http") -> None:
        self._scheme = scheme
        names = {f"{host}:{port}" for host in hosts}
        if port == USUAL_PORTS[scheme]:  # browsers leave it out
            names.update(hosts)
        self._hosts = frozenset(names)
        # Browsers send a cookie to every port of a host: name it by port.
        self.cookie_name = f"max_session_{port}"
        self._lock = threading.Lock()
        self._code = ""
        self._code_ends = 0.0
        self._sessions: dict[str, float] = {}

    def new_code(self) -> str:
        """A fresh one-time code. The one before stops working."""
        with self._lock:
            self._code = secrets.token_urlsafe(CODE_BYTES)
            self._code_ends = time.monotonic() + CODE_SECONDS
            return self._code

    def pair(self, code: str) -> str:
        """Trade the code for a session's Set-Cookie value. Works once."""
        with self._lock:
            if (
                not self._code
                or time.monotonic() > self._code_ends
                or not _same(code, self._code)
            ):
                raise AccessDenied(
                    "This link was used already or is too old. Press Enter in the"
                    " terminal running max serve for a new one.",
                    401,
                )
            self._code = ""
            session = secrets.token_urlsafe(CODE_BYTES)
            self._sessions[session] = time.monotonic() + SESSION_SECONDS
        return (
            f"{self.cookie_name}={session}; Path=/; HttpOnly; SameSite=Strict;"
            f" Max-Age={SESSION_SECONDS}{'; Secure' if self._scheme == 'https' else ''}"
        )

    def check_host(self, hosts: list[str]) -> str:
        """The request's Host, when it's exactly one of ours. A website whose
        name was pointed at this computer sends its own name (DNS rebinding)."""
        if len(hosts) != 1 or hosts[0].lower() not in self._hosts:
            raise AccessDenied("Open Max with the link the terminal shows.")
        return hosts[0].lower()

    def check_origin(
        self, headers: "Message[str, str]", host: str, changes: bool
    ) -> None:
        """Refuse a request another site started. `changes` is True for one
        that isn't a GET: it needs an Origin and Max's own header."""
        origin = headers.get("Origin")
        if origin is not None and origin.lower() != f"{self._scheme}://{host}":
            raise AccessDenied("Another site can't use Max.")
        if headers.get("Sec-Fetch-Site", "none") not in OWN_SITE:
            raise AccessDenied("Another site can't use Max.")
        if changes and (origin is None or headers.get(REQUEST_HEADER) != "1"):
            raise AccessDenied("Only Max's own page can do this.")

    def check_session(self, cookie_header: Optional[str]) -> None:
        session = _cookie(cookie_header, self.cookie_name)
        now = time.monotonic()
        with self._lock:
            self._sessions = {
                name: ends for name, ends in self._sessions.items() if ends > now
            }
            known = [name for name in self._sessions if _same(session, name)]
        if not known:
            raise AccessDenied("Open Max with the link the terminal shows.", 401)


def _same(given: str, expected: str) -> bool:
    """Compare in constant time. compare_digest takes only ASCII text."""
    return hmac.compare_digest(given.encode("utf-8", "replace"), expected.encode())


def _cookie(header: Optional[str], name: str) -> str:
    """One cookie's value, or "". SimpleCookie drops them all when one is odd,
    and other programs on this computer share its cookies with Max."""
    for part in (header or "").split(";"):
        cookie_name, _, value = part.partition("=")
        if cookie_name.strip() == name:
            return value.strip()
    return ""
