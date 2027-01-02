"""How far the work in this thread has come, for whoever shows it.

An engine calls `report(0.4)` without knowing who listens. The queue's worker
and the web page's jobs listen; a plain command doesn't, and then reporting
costs nothing.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Optional

Listener = Callable[[float], None]  # gets the share done, 0 to 1

_listener: ContextVar[Optional[Listener]] = ContextVar("work_listener", default=None)


@contextmanager
def listen(listener: Listener) -> Iterator[None]:
    """Send what the work inside the `with` reports to `listener`."""
    token = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(token)


def current_listener() -> Optional[Listener]:
    """For work that reports from a thread of its own, which has no listener."""
    return _listener.get()


def report(share: float) -> None:
    listener = _listener.get()
    if listener is not None:
        listener(min(max(share, 0.0), 1.0))
