"""RMS sound-level calculation and the event-bus level meter."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from dog_trainer.bus import EventBus
from dog_trainer.clock import Clock
from dog_trainer.events import AudioBlockCaptured, SoundLevelSampled

logger = logging.getLogger(__name__)

SILENCE_FLOOR_DBFS = -120.0


def rms_dbfs(
    samples: NDArray[np.float32] | NDArray[np.float64],
    *,
    floor_dbfs: float = SILENCE_FLOOR_DBFS,
) -> float:
    """Return the RMS level of ``samples`` in dBFS, floored at ``floor_dbfs``.

    Full-scale RMS (all samples at +/-1) maps to 0 dBFS. Silence maps to the
    floor rather than negative infinity.
    """
    if samples.size == 0:
        return floor_dbfs
    data = np.asarray(samples, dtype=np.float64)
    rms = float(np.sqrt(np.mean(np.square(data), dtype=np.float64)))
    if rms <= 0.0:
        return floor_dbfs
    return max(20.0 * math.log10(rms), floor_dbfs)


class LevelMeter:
    """Convert captured audio blocks into :class:`SoundLevelSampled` events."""

    def __init__(
        self,
        bus: EventBus,
        clock: Clock,
        *,
        floor_dbfs: float = SILENCE_FLOOR_DBFS,
    ) -> None:
        self._bus = bus
        self._clock = clock
        self._floor_dbfs = floor_dbfs
        self._unsubscribe: Callable[[], None] | None = bus.subscribe(
            AudioBlockCaptured,
            self._on_block,
        )

    def _on_block(self, event: AudioBlockCaptured) -> None:
        level = rms_dbfs(event.samples, floor_dbfs=self._floor_dbfs)
        self._bus.publish(
            SoundLevelSampled(level_dbfs=level, timestamp=self._clock.now()),
        )

    def close(self) -> None:
        """Stop listening to captured audio blocks. Idempotent."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
            logger.debug("Level meter stopped")
