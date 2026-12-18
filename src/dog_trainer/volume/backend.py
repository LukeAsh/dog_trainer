"""Volume backend protocol and platform selection."""

from __future__ import annotations

import sys
from typing import Literal, Protocol

from dog_trainer.volume.errors import VolumeBackendUnavailableError
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.runner import CommandRunner

BackendChoice = Literal["auto", "pactl", "windows", "fake"]
BACKEND_CHOICES: tuple[BackendChoice, ...] = ("auto", "pactl", "windows", "fake")


def _is_windows() -> bool:
    # Kept as a function so type checkers analyze all platform branches instead
    # of treating non-host-platform code as unreachable.
    return sys.platform == "win32"


def _is_linux() -> bool:
    return sys.platform.startswith("linux")


class VolumeBackend(Protocol):
    """Primitive volume operations implemented by each platform adapter.

    Methods raise :class:`VolumeBackendError` when the OS cannot satisfy the
    request. Percentages passed in are already clamped by the service layer,
    but backends clamp defensively as well.
    """

    @property
    def name(self) -> str:
        """Short backend identifier, for example ``"pactl"``."""
        ...

    def get_default_volume(self) -> VolumeState:
        """Return the default output device's volume and mute state."""
        ...

    def set_default_volume(self, percent: float) -> None:
        """Set the default output device's volume percentage."""
        ...

    def set_default_muted(self, muted: bool) -> None:
        """Mute or unmute the default output device."""
        ...

    def list_apps(self) -> list[AppAudio]:
        """Return currently active controllable app streams or sessions."""
        ...

    def set_app_volume(self, app_id: str, percent: float) -> None:
        """Set the volume of the stream identified by ``app_id``."""
        ...

    def set_app_muted(self, app_id: str, muted: bool) -> None:
        """Mute or unmute the stream identified by ``app_id``."""
        ...


def create_backend(
    choice: BackendChoice = "auto",
    *,
    runner: CommandRunner | None = None,
) -> VolumeBackend:
    """Create the selected backend without silently substituting another one.

    ``auto`` selects the native backend for the current OS. ``fake`` is only
    returned when explicitly requested and is intended for demos and tests.
    The ``runner`` argument is used by tests for the ``pactl`` backend.
    """
    selected = choice
    if selected == "auto":
        if _is_windows():
            selected = "windows"
        elif _is_linux():
            selected = "pactl"
        else:
            raise VolumeBackendUnavailableError(
                f"Unsupported platform {sys.platform!r}; expected Linux or Windows.",
            )

    if selected == "fake":
        from dog_trainer.volume.fake import FakeVolumeBackend

        return FakeVolumeBackend.demo()

    if selected == "windows":
        if not _is_windows():
            raise VolumeBackendUnavailableError(
                "The windows volume backend can only be used on Windows.",
            )
        from dog_trainer.volume.windows import WindowsVolumeBackend

        return WindowsVolumeBackend()

    if selected == "pactl":
        if _is_windows():
            raise VolumeBackendUnavailableError(
                "The pactl volume backend is not available on Windows; use 'windows' or 'auto'.",
            )
        if not _is_linux():
            raise VolumeBackendUnavailableError(
                f"The pactl volume backend is only supported on Linux, not {sys.platform!r}.",
            )
        from dog_trainer.volume.pactl import PactlBackend

        return PactlBackend(runner=runner)

    raise VolumeBackendUnavailableError(f"Unknown volume backend: {choice!r}")
