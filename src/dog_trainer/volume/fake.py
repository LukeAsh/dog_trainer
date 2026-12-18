"""In-memory volume backend for tests and demos."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import replace

from dog_trainer.volume.errors import VolumeBackendError
from dog_trainer.volume.models import AppAudio, VolumeState, clamp_percent


class FakeVolumeBackend:
    """Thread-safe, in-memory implementation of the volume backend protocol."""

    def __init__(
        self,
        *,
        default_volume: float = 50.0,
        muted: bool = False,
        apps: Sequence[AppAudio] = (),
    ) -> None:
        self._lock = threading.RLock()
        self._default = VolumeState(percent=clamp_percent(default_volume), muted=muted)
        self._apps: dict[str, AppAudio] = {app.id: app for app in apps}

    @property
    def name(self) -> str:
        return "fake"

    @classmethod
    def demo(cls) -> FakeVolumeBackend:
        """Return a backend with sample apps for CLI demos and fake runs."""
        return cls(
            default_volume=65.0,
            apps=[
                AppAudio(
                    id="demo-spotify",
                    name="Spotify",
                    binary="spotify",
                    pid=1001,
                    volume=VolumeState(percent=80.0, muted=False),
                ),
                AppAudio(
                    id="demo-firefox",
                    name="Firefox",
                    binary="firefox",
                    pid=1002,
                    volume=VolumeState(percent=50.0, muted=False),
                ),
            ],
        )

    def get_default_volume(self) -> VolumeState:
        with self._lock:
            return self._default

    def set_default_volume(self, percent: float) -> None:
        target = clamp_percent(percent)
        with self._lock:
            self._default = replace(self._default, percent=target)

    def set_default_muted(self, muted: bool) -> None:
        with self._lock:
            self._default = replace(self._default, muted=muted)

    def list_apps(self) -> list[AppAudio]:
        with self._lock:
            return list(self._apps.values())

    def set_app_volume(self, app_id: str, percent: float) -> None:
        target = clamp_percent(percent)
        with self._lock:
            stream = self._require_app(app_id)
            self._apps[app_id] = replace(stream, volume=replace(stream.volume, percent=target))

    def set_app_muted(self, app_id: str, muted: bool) -> None:
        with self._lock:
            stream = self._require_app(app_id)
            self._apps[app_id] = replace(stream, volume=replace(stream.volume, muted=muted))

    def _require_app(self, app_id: str) -> AppAudio:
        try:
            return self._apps[app_id]
        except KeyError as exc:
            raise VolumeBackendError(f"Unknown app audio stream: {app_id!r}") from exc
