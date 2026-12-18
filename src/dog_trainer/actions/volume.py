"""Volume actions built on :class:`VolumeService`."""

from __future__ import annotations

from dataclasses import dataclass

from dog_trainer.volume.service import VolumeService


@dataclass(frozen=True, slots=True)
class SetDefaultVolumeAction:
    """Set the default output volume to a fixed percentage."""

    percent: float
    delay_s: float = 0.0

    @property
    def description(self) -> str:
        return f"set default volume to {self.percent:g}%"

    def execute(self, volumes: VolumeService) -> None:
        volumes.set_default_volume(self.percent)


@dataclass(frozen=True, slots=True)
class ChangeDefaultVolumeAction:
    """Adjust the default output volume by a relative percentage."""

    delta_percent: float
    delay_s: float = 0.0

    @property
    def description(self) -> str:
        return f"change default volume by {self.delta_percent:+g}%"

    def execute(self, volumes: VolumeService) -> None:
        volumes.change_default_volume(self.delta_percent)


@dataclass(frozen=True, slots=True)
class SetDefaultMutedAction:
    """Mute or unmute the default output."""

    muted: bool
    delay_s: float = 0.0

    @property
    def description(self) -> str:
        verb = "mute" if self.muted else "unmute"
        return f"{verb} default output"

    def execute(self, volumes: VolumeService) -> None:
        volumes.set_default_muted(self.muted)


@dataclass(frozen=True, slots=True)
class SetAppVolumeAction:
    """Set every active stream matching ``app`` to a fixed percentage."""

    app: str
    percent: float
    delay_s: float = 0.0

    @property
    def description(self) -> str:
        return f"set {self.app} volume to {self.percent:g}%"

    def execute(self, volumes: VolumeService) -> None:
        volumes.set_app_volume(self.app, self.percent)


@dataclass(frozen=True, slots=True)
class ChangeAppVolumeAction:
    """Adjust every active stream matching ``app`` by a relative percentage."""

    app: str
    delta_percent: float
    delay_s: float = 0.0

    @property
    def description(self) -> str:
        return f"change {self.app} volume by {self.delta_percent:+g}%"

    def execute(self, volumes: VolumeService) -> None:
        volumes.change_app_volume(self.app, self.delta_percent)


@dataclass(frozen=True, slots=True)
class SetAppMutedAction:
    """Mute or unmute every active stream matching ``app``."""

    app: str
    muted: bool
    delay_s: float = 0.0

    @property
    def description(self) -> str:
        verb = "mute" if self.muted else "unmute"
        return f"{verb} {self.app} output"

    def execute(self, volumes: VolumeService) -> None:
        volumes.set_app_muted(self.app, self.muted)
