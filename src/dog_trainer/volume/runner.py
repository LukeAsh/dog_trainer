"""Subprocess abstraction used by CLI-based volume backends."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from dog_trainer.volume.errors import VolumeBackendUnavailableError, VolumeCommandError


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Captured result of one external command."""

    returncode: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    """Execute an external command without a shell."""

    def run(self, args: Sequence[str], *, timeout: float = 5.0) -> CommandResult:
        """Run ``args`` and return its captured output.

        Raises:
            VolumeBackendUnavailableError: The executable does not exist.
            VolumeCommandError: The command could not be started or timed out.
        """
        ...


class SubprocessRunner:
    """Default :class:`CommandRunner` backed by :mod:`subprocess`."""

    def run(self, args: Sequence[str], *, timeout: float = 5.0) -> CommandResult:
        command = list(args)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise VolumeBackendUnavailableError(
                f"Executable not found: {command[0]!r}. Is it installed and on PATH?",
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise VolumeCommandError(
                f"Command timed out after {timeout:g}s: {' '.join(command)}",
            ) from exc
        except OSError as exc:
            raise VolumeCommandError(f"Could not run {command[0]!r}: {exc}") from exc
        return CommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )
