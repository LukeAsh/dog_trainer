"""Immutable events published on the in-process event bus."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class CaptureStarted:
    """The capture source opened its input stream."""

    device: str
    sample_rate_hz: int
    channels: int
    timestamp: float


@dataclass(frozen=True, slots=True)
class AudioBlockCaptured:
    """A mono block of audio samples captured from the input device."""

    samples: NDArray[np.float32]
    sample_rate_hz: int
    timestamp: float


@dataclass(frozen=True, slots=True)
class SoundLevelSampled:
    """The computed RMS level of one captured block, in dBFS."""

    level_dbfs: float
    timestamp: float


@dataclass(frozen=True, slots=True)
class TriggerFired:
    """The sound level exceeded the configured threshold while armed."""

    level_dbfs: float
    threshold_dbfs: float
    timestamp: float


@dataclass(frozen=True, slots=True)
class ActionSucceeded:
    """An action completed without raising."""

    action: str
    timestamp: float


@dataclass(frozen=True, slots=True)
class ActionFailed:
    """An action raised an exception; other actions still run."""

    action: str
    error: str
    timestamp: float


@dataclass(frozen=True, slots=True)
class CaptureStopped:
    """The capture source stopped normally."""

    timestamp: float


@dataclass(frozen=True, slots=True)
class CaptureFailed:
    """The capture source stopped unexpectedly."""

    error: str
    timestamp: float


type Event = (
    CaptureStarted
    | AudioBlockCaptured
    | SoundLevelSampled
    | TriggerFired
    | ActionSucceeded
    | ActionFailed
    | CaptureStopped
    | CaptureFailed
)
