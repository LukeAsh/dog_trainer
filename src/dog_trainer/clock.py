"""Time sources used by the runtime."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    """A source of monotonic timestamps in seconds."""

    def now(self) -> float:
        """Return the current monotonic time in seconds."""
        ...

    def sleep(self, seconds: float) -> None:
        """Block for ``seconds``.

        Delayed actions use this instead of calling :func:`time.sleep`
        directly so tests can advance a fake clock without waiting.
        """
        ...


class MonotonicClock:
    """Default clock backed by :mod:`time`."""

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0.0:
            time.sleep(seconds)
