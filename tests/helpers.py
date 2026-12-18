"""Shared test doubles and helpers."""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from dog_trainer.volume.runner import CommandResult

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "fixtures"
PACTL_FIXTURES_DIR = FIXTURES_DIR / "pactl"


class FakeClock:
    """Manually advanced monotonic clock."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        self._now += seconds
        return self._now

    def set(self, value: float) -> None:
        self._now = value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)


class FakeRunner:
    """Queue-based CommandRunner test double."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], float]] = []
        self._responses: deque[CommandResult | Exception] = deque()

    def queue_result(self, *, stdout: str = "", stderr: str = "", returncode: int = 0) -> None:
        self._responses.append(CommandResult(returncode=returncode, stdout=stdout, stderr=stderr))

    def queue_json(self, payload: Any, *, returncode: int = 0, stderr: str = "") -> None:
        self.queue_result(stdout=json.dumps(payload), stderr=stderr, returncode=returncode)

    def queue_exception(self, exc: Exception) -> None:
        self._responses.append(exc)

    def run(self, args: Sequence[str], *, timeout: float = 5.0) -> CommandResult:
        command = list(args)
        self.calls.append((command, timeout))
        if not self._responses:
            raise AssertionError(f"Unexpected command: {command!r}")
        response = self._responses.popleft()
        if isinstance(response, Exception):
            raise response
        return response


def read_pactl_fixture(name: str) -> Any:
    return json.loads((PACTL_FIXTURES_DIR / name).read_text(encoding="utf-8"))


def wait_until(predicate: Callable[[], bool], *, timeout: float = 3.0) -> None:
    """Poll ``predicate`` until it is true or fail the test after ``timeout``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(f"Condition was not met within {timeout}s")
