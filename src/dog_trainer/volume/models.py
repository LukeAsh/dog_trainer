"""Platform-independent volume models."""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_VOLUME_PERCENT = 0.0
MAX_VOLUME_PERCENT = 100.0


def clamp_percent(value: float) -> float:
    """Validate finiteness and clamp a percentage to the inclusive 0-100 range."""
    if not math.isfinite(value):
        raise ValueError(f"volume percent must be a finite number, got {value!r}")
    return max(MIN_VOLUME_PERCENT, min(MAX_VOLUME_PERCENT, value))


@dataclass(frozen=True, slots=True)
class VolumeState:
    """Volume and mute state of the default output or one app stream."""

    percent: float
    muted: bool = False

    def __post_init__(self) -> None:
        if not math.isfinite(self.percent) or not (
            MIN_VOLUME_PERCENT <= self.percent <= MAX_VOLUME_PERCENT
        ):
            raise ValueError(f"volume percent must be between 0 and 100, got {self.percent!r}")


@dataclass(frozen=True, slots=True)
class AppAudio:
    """One active app-controlled audio stream or session."""

    id: str
    name: str
    binary: str | None
    pid: int | None
    volume: VolumeState
