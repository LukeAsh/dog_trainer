"""Run configured actions on a single serial worker thread."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Sequence

from dog_trainer.actions.base import Action
from dog_trainer.bus import EventBus
from dog_trainer.clock import Clock
from dog_trainer.events import ActionFailed, ActionSucceeded, TriggerFired
from dog_trainer.volume.service import VolumeService

logger = logging.getLogger(__name__)

_JOB = tuple[Action, ...]


class ActionDispatcher:
    """Subscribe to triggers and execute actions off the publishing thread.

    Jobs are executed in trigger order by one background thread, so relative
    adjustments cannot race with each other. Each action is independent: an
    exception produces :class:`ActionFailed` and the remaining actions still
    run.
    """

    def __init__(
        self,
        bus: EventBus,
        volumes: VolumeService,
        clock: Clock,
        actions: Sequence[Action],
    ) -> None:
        self._bus = bus
        self._volumes = volumes
        self._clock = clock
        self._actions: _JOB = tuple(actions)
        self._queue: queue.Queue[_JOB | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._accepting = False
        self._closed = False

    def start(self) -> None:
        """Start the worker and subscribe to triggers. Idempotent while running."""
        if self._closed:
            raise RuntimeError("ActionDispatcher cannot be restarted after stop()")
        if self._thread is not None:
            return
        self._accepting = True
        self._unsubscribe = self._bus.subscribe(TriggerFired, self._on_trigger)
        self._thread = threading.Thread(
            target=self._run,
            name="dog-trainer-actions",
            daemon=True,
        )
        self._thread.start()

    def stop(self, *, timeout: float = 10.0) -> None:
        """Stop accepting triggers, drain queued jobs, and join the worker."""
        if self._closed:
            return
        self._closed = True
        self._accepting = False
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        thread = self._thread
        if thread is None:
            return
        self._queue.put(None)
        thread.join(timeout)
        if thread.is_alive():
            logger.warning("Action worker did not finish within %.1fs", timeout)
        else:
            self._thread = None

    def _on_trigger(self, _event: TriggerFired) -> None:
        if not self._accepting:
            return
        self._queue.put(self._actions)

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            for action in job:
                self._execute(action)

    def _execute(self, action: Action) -> None:
        try:
            if action.delay_s > 0.0:
                logger.info("Waiting %.2fs before action: %s", action.delay_s, action.description)
                self._clock.sleep(action.delay_s)
            action.execute(self._volumes)
        except Exception as exc:
            description = action.description
            logger.exception("Action failed: %s", description)
            self._bus.publish(
                ActionFailed(
                    action=description,
                    error=f"{type(exc).__name__}: {exc}",
                    timestamp=self._clock.now(),
                ),
            )
        else:
            description = action.description
            logger.info("Action succeeded: %s", description)
            self._bus.publish(
                ActionSucceeded(action=description, timestamp=self._clock.now()),
            )
