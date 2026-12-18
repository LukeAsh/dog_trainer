"""Threshold trigger policy."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable

from dog_trainer.audio.level import SILENCE_FLOOR_DBFS
from dog_trainer.bus import EventBus
from dog_trainer.clock import Clock
from dog_trainer.events import SoundLevelSampled, TriggerFired

logger = logging.getLogger(__name__)

MAX_THRESHOLD_DBFS = 0.0


class TriggerPolicy:
    """Fire once when loud, suppress for a cooldown, then re-arm unconditionally.

    The policy starts armed. A sample at or above ``threshold_dbfs`` while
    armed publishes :class:`TriggerFired` and starts a cooldown. Samples during
    the cooldown are ignored. Once the cooldown has elapsed the policy is armed
    again regardless of the current level, so a continuously loud source fires
    again at most once per cooldown period.
    """

    def __init__(
        self,
        bus: EventBus,
        clock: Clock,
        *,
        threshold_dbfs: float,
        cooldown_s: float,
    ) -> None:
        if not math.isfinite(threshold_dbfs) or not (
            SILENCE_FLOOR_DBFS <= threshold_dbfs <= MAX_THRESHOLD_DBFS
        ):
            raise ValueError(
                f"threshold_dbfs must be between {SILENCE_FLOOR_DBFS:g} and "
                f"{MAX_THRESHOLD_DBFS:g}, got {threshold_dbfs!r}",
            )
        if not math.isfinite(cooldown_s) or cooldown_s <= 0.0:
            raise ValueError(f"cooldown_s must be greater than 0, got {cooldown_s!r}")

        self._bus = bus
        self._clock = clock
        self._threshold_dbfs = threshold_dbfs
        self._cooldown_s = cooldown_s
        self._armed = True
        self._rearm_at = 0.0
        self._unsubscribe: Callable[[], None] | None = bus.subscribe(
            SoundLevelSampled,
            self._on_sample,
        )

    @property
    def armed(self) -> bool:
        """Whether the next loud enough sample will fire a trigger."""
        return self._armed

    def _on_sample(self, event: SoundLevelSampled) -> None:
        now = self._clock.now()
        if not self._armed and now >= self._rearm_at:
            self._armed = True
            logger.debug("Trigger re-armed")

        if self._armed and event.level_dbfs >= self._threshold_dbfs:
            self._armed = False
            self._rearm_at = now + self._cooldown_s
            logger.info(
                "Sound level %.1f dBFS reached threshold %.1f dBFS; trigger fired "
                "(re-arming in %.2fs)",
                event.level_dbfs,
                self._threshold_dbfs,
                self._cooldown_s,
            )
            self._bus.publish(
                TriggerFired(
                    level_dbfs=event.level_dbfs,
                    threshold_dbfs=self._threshold_dbfs,
                    timestamp=now,
                ),
            )

    def close(self) -> None:
        """Stop listening for sound level samples. Idempotent."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
            logger.debug("Trigger policy stopped")
