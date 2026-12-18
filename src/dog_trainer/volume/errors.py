"""Exceptions raised by the volume layer."""

from __future__ import annotations


class VolumeError(Exception):
    """Base class for all volume-related errors."""


class VolumeBackendError(VolumeError):
    """The platform volume backend could not complete an operation."""


class VolumeBackendUnavailableError(VolumeBackendError):
    """The selected backend is not supported or its prerequisites are missing."""


class VolumeCommandError(VolumeBackendError):
    """An external volume command failed, timed out, or could not be started."""


class VolumeParseError(VolumeBackendError):
    """A backend returned data that could not be parsed."""


class AppNotFoundError(VolumeError):
    """No active audio stream or session matched an app selector."""

    def __init__(self, query: str) -> None:
        self.query = query
        super().__init__(f"No active app audio stream matches {query!r}")
