"""Time sources used by the runtime."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    """A source of monotonic timestamps in seconds."""

    def now(self) -> float:
        """Return the current monotonic time in seconds."""
        ...


class MonotonicClock:
    """Default clock backed by :func:`time.monotonic`."""

    def now(self) -> float:
        return time.monotonic()
