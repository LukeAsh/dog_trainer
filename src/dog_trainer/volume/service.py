"""High-level, platform-independent volume helper API."""

from __future__ import annotations

import logging

from dog_trainer.volume.backend import VolumeBackend
from dog_trainer.volume.errors import AppNotFoundError
from dog_trainer.volume.models import AppAudio, VolumeState, clamp_percent

logger = logging.getLogger(__name__)


def normalize_app_name(value: str) -> str:
    """Normalize an app name or binary for matching.

    Matching is case-insensitive and ignores directory components and a
    trailing ``.exe``. For example, ``C:\\Program Files\\Spotify\\Spotify.exe``
    and ``spotify`` both normalize to ``spotify``.
    """
    normalized = value.strip().casefold().replace("\\", "/")
    normalized = normalized.rsplit("/", 1)[-1]
    if normalized.endswith(".exe"):
        normalized = normalized[:-4]
    return normalized


class VolumeService:
    """Convenience helpers for default-output and per-app volume control.

    All mutating helpers clamp the final percentage to ``0-100``. App helpers
    resolve matching streams freshly on every call, because stream and session
    identifiers can change whenever an app restarts or starts new playback.
    """

    def __init__(self, backend: VolumeBackend) -> None:
        self._backend = backend

    @property
    def backend_name(self) -> str:
        """Identifier of the underlying backend."""
        return self._backend.name

    def get_default_volume(self) -> VolumeState:
        """Return the default output device's volume and mute state."""
        return self._backend.get_default_volume()

    def set_default_volume(self, percent: float) -> None:
        """Set the default output device's volume to ``percent`` (clamped)."""
        self._backend.set_default_volume(clamp_percent(percent))

    def change_default_volume(self, delta: float) -> None:
        """Adjust the default output device's volume by ``delta`` percentage points."""
        current = self._backend.get_default_volume()
        self._backend.set_default_volume(clamp_percent(current.percent + delta))

    def set_default_muted(self, muted: bool) -> None:
        """Mute or unmute the default output device."""
        self._backend.set_default_muted(muted)

    def list_apps(self, query: str | None = None) -> list[AppAudio]:
        """List active app streams, optionally filtered by an app selector."""
        apps = self._backend.list_apps()
        if query is None:
            return apps
        needle = self._require_query(query)
        return [app for app in apps if self._matches(app, needle)]

    def set_app_volume(self, app: str, percent: float) -> None:
        """Set every active stream matching ``app`` to ``percent`` (clamped)."""
        target = clamp_percent(percent)
        for stream in self._resolve_apps(app):
            self._backend.set_app_volume(stream.id, target)

    def change_app_volume(self, app: str, delta: float) -> None:
        """Adjust every active stream matching ``app`` by ``delta`` percentage points."""
        streams = self._resolve_apps(app)
        for stream in streams:
            target = clamp_percent(stream.volume.percent + delta)
            self._backend.set_app_volume(stream.id, target)

    def set_app_muted(self, app: str, muted: bool) -> None:
        """Mute or unmute every active stream matching ``app``."""
        for stream in self._resolve_apps(app):
            self._backend.set_app_muted(stream.id, muted)

    def _resolve_apps(self, app: str) -> list[AppAudio]:
        needle = self._require_query(app)
        matches = [stream for stream in self._backend.list_apps() if self._matches(stream, needle)]
        if not matches:
            raise AppNotFoundError(app)
        return matches

    @staticmethod
    def _require_query(query: str) -> str:
        needle = normalize_app_name(query)
        if not needle:
            raise ValueError("app selector must not be empty")
        return needle

    @staticmethod
    def _matches(stream: AppAudio, needle: str) -> bool:
        candidates = [stream.name]
        if stream.binary is not None:
            candidates.append(stream.binary)
        return any(normalize_app_name(candidate) == needle for candidate in candidates)
