"""TOML configuration models and loader."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from dog_trainer.audio.level import SILENCE_FLOOR_DBFS
from dog_trainer.volume.backend import BackendChoice


class ConfigError(Exception):
    """A configuration file could not be read or failed validation."""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class AudioConfig(_StrictModel):
    """Audio capture settings."""

    device: str | int = "default"
    block_ms: int = Field(default=50, ge=10, le=1000)

    @field_validator("device")
    @classmethod
    def _validate_device(cls, value: str | int) -> str | int:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("device must not be empty; use 'default', a name, or an index")
            return stripped
        if value < 0:
            raise ValueError("device index must be non-negative")
        return value

    @property
    def device_selector(self) -> str | int | None:
        """Return the sounddevice selector, or ``None`` for the OS default input."""
        if isinstance(self.device, str):
            if self.device.casefold() == "default":
                return None
            if self.device.isdecimal():
                return int(self.device)
        return self.device


class VolumeConfig(_StrictModel):
    """Volume backend selection."""

    backend: BackendChoice = "auto"


class TriggerConfig(_StrictModel):
    """Threshold and cooldown settings."""

    threshold_dbfs: float = Field(ge=SILENCE_FLOOR_DBFS, le=0.0)
    cooldown_s: float = Field(gt=0.0, le=86_400.0)


class _ActionConfig(_StrictModel):
    """Fields shared by every action."""

    delay_s: float = Field(default=0.0, ge=0.0, le=86_400.0)


class SetDefaultVolumeConfig(_ActionConfig):
    """Set the default output volume."""

    type: Literal["set_default_volume"]
    percent: float = Field(ge=0.0, le=100.0)


class ChangeDefaultVolumeConfig(_ActionConfig):
    """Adjust the default output volume by a relative amount."""

    type: Literal["change_default_volume"]
    delta_percent: float = Field(ge=-100.0, le=100.0)


class SetDefaultMutedConfig(_ActionConfig):
    """Mute or unmute the default output."""

    type: Literal["set_default_muted"]
    muted: bool


class SetAppVolumeConfig(_ActionConfig):
    """Set every stream matching ``app`` to a fixed volume."""

    type: Literal["set_app_volume"]
    app: str
    percent: float = Field(ge=0.0, le=100.0)

    @field_validator("app")
    @classmethod
    def _validate_app(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("app must not be empty")
        return stripped


class ChangeAppVolumeConfig(_ActionConfig):
    """Adjust every stream matching ``app`` by a relative amount."""

    type: Literal["change_app_volume"]
    app: str
    delta_percent: float = Field(ge=-100.0, le=100.0)

    @field_validator("app")
    @classmethod
    def _validate_app(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("app must not be empty")
        return stripped


class SetAppMutedConfig(_ActionConfig):
    """Mute or unmute every stream matching ``app``."""

    type: Literal["set_app_muted"]
    app: str
    muted: bool

    @field_validator("app")
    @classmethod
    def _validate_app(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("app must not be empty")
        return stripped


ActionConfig = Annotated[
    SetDefaultVolumeConfig
    | ChangeDefaultVolumeConfig
    | SetDefaultMutedConfig
    | SetAppVolumeConfig
    | ChangeAppVolumeConfig
    | SetAppMutedConfig,
    Field(discriminator="type"),
]


class AppConfig(_StrictModel):
    """Validated root configuration."""

    audio: AudioConfig = Field(default_factory=AudioConfig)
    volume: VolumeConfig = Field(default_factory=VolumeConfig)
    trigger: TriggerConfig
    actions: list[ActionConfig] = Field(min_length=1)


def _format_validation_error(exc: ValidationError) -> str:
    lines: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "config"
        lines.append(f"  {location}: {error['msg']}")
    return "\n".join(lines)


def load_config(path: Path) -> AppConfig:
    """Read and validate a TOML configuration file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Cannot read config file {path}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(
            f"Invalid configuration in {path}:\n{_format_validation_error(exc)}",
        ) from exc
