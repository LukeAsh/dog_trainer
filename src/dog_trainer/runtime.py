"""Composition root and application lifecycle."""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Sequence
from enum import Enum
from types import FrameType
from typing import Any

from dog_trainer.actions.base import Action
from dog_trainer.actions.dispatcher import ActionDispatcher
from dog_trainer.actions.volume import (
    ChangeAppVolumeAction,
    ChangeDefaultVolumeAction,
    SetAppMutedAction,
    SetAppVolumeAction,
    SetDefaultMutedAction,
    SetDefaultVolumeAction,
)
from dog_trainer.audio.errors import AudioCaptureError
from dog_trainer.audio.level import LevelMeter
from dog_trainer.audio.source import AudioSource, CaptureInfo, SoundDeviceSource
from dog_trainer.bus import EventBus
from dog_trainer.clock import Clock, MonotonicClock
from dog_trainer.config import (
    ActionConfig,
    AppConfig,
    ChangeAppVolumeConfig,
    ChangeDefaultVolumeConfig,
    SetAppMutedConfig,
    SetAppVolumeConfig,
    SetDefaultMutedConfig,
    SetDefaultVolumeConfig,
)
from dog_trainer.events import CaptureFailed
from dog_trainer.trigger import TriggerPolicy
from dog_trainer.volume.backend import BackendChoice, create_backend
from dog_trainer.volume.service import VolumeService

logger = logging.getLogger(__name__)


class _Unset(Enum):
    UNSET = "unset"


_UNSET = _Unset.UNSET


class _StopSignal(Exception):
    """Raised by the signal handler to unwind the main loop cleanly."""


def _raise_stop_signal(signum: int, _frame: FrameType | None) -> None:
    raise _StopSignal(f"Received signal {signum}")


def build_actions(action_configs: Sequence[ActionConfig]) -> tuple[Action, ...]:
    """Convert validated action configuration into executable actions."""
    actions: list[Action] = []
    for action_config in action_configs:
        if isinstance(action_config, SetDefaultVolumeConfig):
            actions.append(
                SetDefaultVolumeAction(
                    percent=action_config.percent,
                    delay_s=action_config.delay_s,
                ),
            )
        elif isinstance(action_config, ChangeDefaultVolumeConfig):
            actions.append(
                ChangeDefaultVolumeAction(
                    delta_percent=action_config.delta_percent,
                    delay_s=action_config.delay_s,
                ),
            )
        elif isinstance(action_config, SetDefaultMutedConfig):
            actions.append(
                SetDefaultMutedAction(
                    muted=action_config.muted,
                    delay_s=action_config.delay_s,
                ),
            )
        elif isinstance(action_config, SetAppVolumeConfig):
            actions.append(
                SetAppVolumeAction(
                    app=action_config.app,
                    percent=action_config.percent,
                    delay_s=action_config.delay_s,
                ),
            )
        elif isinstance(action_config, ChangeAppVolumeConfig):
            actions.append(
                ChangeAppVolumeAction(
                    app=action_config.app,
                    delta_percent=action_config.delta_percent,
                    delay_s=action_config.delay_s,
                ),
            )
        elif isinstance(action_config, SetAppMutedConfig):
            actions.append(
                SetAppMutedAction(
                    app=action_config.app,
                    muted=action_config.muted,
                    delay_s=action_config.delay_s,
                ),
            )
        else:
            raise TypeError(f"Unsupported action configuration: {action_config!r}")
    return tuple(actions)


class SoundTriggerRuntime:
    """Owns the wired pipeline and coordinates start, run, and shutdown."""

    def __init__(
        self,
        *,
        bus: EventBus,
        source: AudioSource,
        level_meter: LevelMeter,
        policy: TriggerPolicy,
        dispatcher: ActionDispatcher,
    ) -> None:
        self._bus = bus
        self._source = source
        self._level_meter = level_meter
        self._policy = policy
        self._dispatcher = dispatcher
        self._running = False
        self._stop_event = threading.Event()

    def start(self) -> CaptureInfo:
        """Start the action worker and audio capture."""
        if self._running:
            raise RuntimeError("Runtime is already running")
        self._dispatcher.start()
        try:
            info = self._source.start()
        except Exception:
            self._dispatcher.stop()
            raise
        self._running = True
        return info

    def stop(self) -> None:
        """Stop capture, drain actions, and unsubscribe all listeners. Idempotent."""
        if not self._running:
            # A failed start() already stopped the dispatcher, but closing here
            # keeps cleanup in a finally block safe and idempotent.
            self._dispatcher.stop()
            self._level_meter.close()
            self._policy.close()
            return
        self._running = False
        try:
            self._source.stop()
        finally:
            try:
                self._dispatcher.stop()
            finally:
                self._level_meter.close()
                self._policy.close()

    def run_forever(self) -> None:
        """Start and block until interrupted, signalled, or capture fails.

        SIGINT and SIGTERM trigger an orderly shutdown when called from the
        main thread. If capture fails while running, shutdown completes and the
        failure is raised as :class:`AudioCaptureError` afterwards.
        """
        previous_handlers = self._install_signal_handlers()
        failure: list[str] = []

        def on_capture_failed(event: CaptureFailed) -> None:
            failure.append(event.error)
            self._stop_event.set()

        unsubscribe = self._bus.subscribe(CaptureFailed, on_capture_failed)
        self._stop_event.clear()
        try:
            self.start()
            logger.info("Running; press Ctrl+C to stop")
            while not self._stop_event.wait(0.5):
                pass
        except (KeyboardInterrupt, _StopSignal):
            logger.info("Shutdown requested")
        finally:
            unsubscribe()
            self.stop()
            self._restore_signal_handlers(previous_handlers)

        if failure:
            raise AudioCaptureError(failure[0])

    @staticmethod
    def _install_signal_handlers() -> dict[int, Any]:
        if threading.current_thread() is not threading.main_thread():
            return {}
        installed: dict[int, Any] = {}
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                previous = signal.getsignal(signum)
                signal.signal(signum, _raise_stop_signal)
            except (ValueError, OSError):
                continue
            installed[signum] = previous
        return installed

    @staticmethod
    def _restore_signal_handlers(previous: dict[int, Any]) -> None:
        for signum, handler in previous.items():
            try:
                signal.signal(signum, handler)
            except (ValueError, OSError):
                continue


def compose_runtime(
    config: AppConfig,
    *,
    backend_choice: BackendChoice | None = None,
    device: str | int | _Unset | None = _UNSET,
    clock: Clock | None = None,
) -> SoundTriggerRuntime:
    """Wire all components from validated configuration."""
    selected_clock: Clock = clock or MonotonicClock()
    bus = EventBus()

    backend = create_backend(backend_choice or config.volume.backend)
    volumes = VolumeService(backend)
    actions = build_actions(config.actions)
    dispatcher = ActionDispatcher(bus, volumes, selected_clock, actions)

    level_meter = LevelMeter(bus, selected_clock)
    policy = TriggerPolicy(
        bus,
        selected_clock,
        threshold_dbfs=config.trigger.threshold_dbfs,
        cooldown_s=config.trigger.cooldown_s,
    )

    selector = config.audio.device_selector if isinstance(device, _Unset) else device
    source = SoundDeviceSource(
        bus,
        selected_clock,
        device=selector,
        block_ms=config.audio.block_ms,
    )
    return SoundTriggerRuntime(
        bus=bus,
        source=source,
        level_meter=level_meter,
        policy=policy,
        dispatcher=dispatcher,
    )
