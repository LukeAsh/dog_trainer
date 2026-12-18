import threading
from dataclasses import dataclass, field

import numpy as np
import pytest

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
from dog_trainer.audio.source import CaptureInfo
from dog_trainer.bus import EventBus
from dog_trainer.config import (
    ChangeAppVolumeConfig,
    ChangeDefaultVolumeConfig,
    SetAppMutedConfig,
    SetAppVolumeConfig,
    SetDefaultMutedConfig,
    SetDefaultVolumeConfig,
)
from dog_trainer.events import (
    ActionFailed,
    ActionSucceeded,
    AudioBlockCaptured,
    CaptureFailed,
    CaptureStarted,
    CaptureStopped,
    TriggerFired,
)
from dog_trainer.runtime import SoundTriggerRuntime, build_actions, compose_runtime
from dog_trainer.trigger import TriggerPolicy
from dog_trainer.volume.fake import FakeVolumeBackend
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.service import VolumeService
from tests.helpers import FakeClock, wait_until

THRESHOLD_DBFS = -25.0
LOUD_AMPLITUDE = 0.1  # constant block -> RMS 0.1 -> -20 dBFS
QUIET_AMPLITUDE = 0.01  # constant block -> RMS 0.01 -> -40 dBFS


class SyntheticAudioSource:
    """In-memory AudioSource that publishes the same events as the real source."""

    def __init__(self, bus: EventBus, clock: FakeClock) -> None:
        self.bus = bus
        self.clock = clock
        self.started = False
        self.start_calls = 0
        self.stop_calls = 0

    def start(self) -> CaptureInfo:
        if self.started:
            raise AudioCaptureError("already running")
        self.started = True
        self.start_calls += 1
        info = CaptureInfo(
            device_index=0,
            device_name="Synthetic Microphone",
            sample_rate_hz=48000,
            opened_channels=1,
            block_frames=2400,
        )
        self.bus.publish(
            CaptureStarted(
                device=info.device_name,
                sample_rate_hz=info.sample_rate_hz,
                channels=info.opened_channels,
                timestamp=self.clock.now(),
            ),
        )
        return info

    def stop(self) -> None:
        if not self.started:
            return
        self.started = False
        self.stop_calls += 1
        self.bus.publish(CaptureStopped(timestamp=self.clock.now()))

    def emit_block(self, samples: np.ndarray) -> None:
        self.bus.publish(
            AudioBlockCaptured(
                samples=np.asarray(samples, dtype=np.float32),
                sample_rate_hz=48000,
                timestamp=self.clock.now(),
            ),
        )

    def emit_amplitude(self, amplitude: float) -> None:
        self.emit_block(np.full(2400, amplitude, dtype=np.float32))

    def fail(self, message: str = "Microphone disconnected") -> None:
        self.bus.publish(CaptureFailed(error=message, timestamp=self.clock.now()))


@dataclass
class Harness:
    clock: FakeClock
    bus: EventBus
    backend: FakeVolumeBackend
    service: VolumeService
    dispatcher: ActionDispatcher
    meter: LevelMeter
    policy: TriggerPolicy
    source: SyntheticAudioSource
    runtime: SoundTriggerRuntime
    triggers: list[TriggerFired] = field(default_factory=list)
    succeeded: list[ActionSucceeded] = field(default_factory=list)
    failed: list[ActionFailed] = field(default_factory=list)
    capture_started: list[CaptureStarted] = field(default_factory=list)
    capture_stopped: list[CaptureStopped] = field(default_factory=list)
    capture_failed: list[CaptureFailed] = field(default_factory=list)


def make_harness(
    actions: list[Action],
    *,
    backend: FakeVolumeBackend | None = None,
    threshold_dbfs: float = THRESHOLD_DBFS,
    cooldown_s: float = 5.0,
) -> Harness:
    clock = FakeClock(start=0.0)
    bus = EventBus()
    if backend is None:
        backend = FakeVolumeBackend(
            default_volume=70.0,
            apps=[
                AppAudio(
                    id="spotify-1",
                    name="Spotify",
                    binary="spotify",
                    pid=100,
                    volume=VolumeState(80.0, False),
                ),
            ],
        )
    service = VolumeService(backend)
    dispatcher = ActionDispatcher(bus, service, clock, actions)
    meter = LevelMeter(bus, clock)
    policy = TriggerPolicy(bus, clock, threshold_dbfs=threshold_dbfs, cooldown_s=cooldown_s)
    source = SyntheticAudioSource(bus, clock)
    harness = Harness(
        clock=clock,
        bus=bus,
        backend=backend,
        service=service,
        dispatcher=dispatcher,
        meter=meter,
        policy=policy,
        source=source,
        runtime=SoundTriggerRuntime(
            bus=bus,
            source=source,
            level_meter=meter,
            policy=policy,
            dispatcher=dispatcher,
        ),
    )
    bus.subscribe(TriggerFired, harness.triggers.append)
    bus.subscribe(ActionSucceeded, harness.succeeded.append)
    bus.subscribe(ActionFailed, harness.failed.append)
    bus.subscribe(CaptureStarted, harness.capture_started.append)
    bus.subscribe(CaptureStopped, harness.capture_stopped.append)
    bus.subscribe(CaptureFailed, harness.capture_failed.append)
    return harness


def test_full_pipeline_quiet_then_loud_trigger() -> None:
    # Noise-free constant blocks produce exactly -40 dBFS and -20 dBFS.
    harness = make_harness(
        [
            SetDefaultVolumeAction(percent=20.0),
            ChangeAppVolumeAction(app="spotify", delta_percent=-15.0),
        ],
    )
    harness.runtime.start()
    try:
        assert harness.capture_started[0].device == "Synthetic Microphone"

        harness.source.emit_amplitude(QUIET_AMPLITUDE)
        assert harness.triggers == []
        assert harness.succeeded == []

        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        wait_until(lambda: len(harness.succeeded) == 2)

        assert len(harness.triggers) == 1
        assert harness.triggers[0].level_dbfs == pytest.approx(-20.0, abs=1e-5)
        assert harness.triggers[0].threshold_dbfs == THRESHOLD_DBFS
        assert harness.triggers[0].timestamp == 0.0
        assert harness.backend.get_default_volume().percent == 20.0
        assert harness.backend.list_apps()[0].volume.percent == 65.0
        assert harness.failed == []
    finally:
        harness.runtime.stop()

    assert harness.source.started is False
    assert len(harness.capture_stopped) == 1
    # Stop is idempotent.
    harness.runtime.stop()
    assert harness.source.stop_calls == 1


def test_cooldown_rearm_end_to_end() -> None:
    harness = make_harness([SetDefaultVolumeAction(percent=20.0)], cooldown_s=5.0)
    harness.runtime.start()
    try:
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        wait_until(lambda: len(harness.succeeded) == 1)
        assert len(harness.triggers) == 1

        harness.clock.set(4.0)
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        assert len(harness.triggers) == 1  # suppressed during cooldown

        harness.clock.set(5.0)
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        wait_until(lambda: len(harness.succeeded) == 2)
        assert [event.timestamp for event in harness.triggers] == [0.0, 5.0]
        assert harness.triggers[1].level_dbfs == pytest.approx(-20.0, abs=1e-5)
    finally:
        harness.runtime.stop()


def test_timed_unmute_play_mute_workflow_rearms_one_second_after_mute() -> None:
    harness = make_harness(
        [
            SetDefaultMutedAction(muted=False),
            SetDefaultVolumeAction(percent=100.0),
            SetDefaultMutedAction(muted=True, delay_s=29.0),
        ],
        cooldown_s=30.0,
    )
    harness.runtime.start()
    try:
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        wait_until(lambda: len(harness.succeeded) == 3)

        # The delayed action advanced the shared clock to t=29.
        assert harness.clock.now() == 29.0
        assert harness.clock.sleeps == [29.0]
        assert harness.backend.get_default_volume() == VolumeState(percent=100.0, muted=True)
        assert len(harness.triggers) == 1

        # Still inside the 30-second cooldown: a bark is ignored.
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        assert len(harness.triggers) == 1

        # One second after mute (t=30), the trigger re-arms for the next bark.
        harness.clock.set(30.0)
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        wait_until(lambda: len(harness.succeeded) == 6)
        assert [event.timestamp for event in harness.triggers] == [0.0, 30.0]
        assert harness.backend.get_default_volume() == VolumeState(percent=100.0, muted=True)
        assert harness.clock.sleeps == [29.0, 29.0]
    finally:
        harness.runtime.stop()


def test_failing_app_action_does_not_block_default_volume_action() -> None:
    harness = make_harness(
        [
            SetAppVolumeAction(app="Missing", percent=10.0),
            ChangeDefaultVolumeAction(delta_percent=-10.0),
        ],
    )
    harness.runtime.start()
    try:
        harness.source.emit_amplitude(LOUD_AMPLITUDE)
        wait_until(lambda: len(harness.failed) == 1 and len(harness.succeeded) == 1)
    finally:
        harness.runtime.stop()

    assert harness.failed[0].action == "set Missing volume to 10%"
    assert harness.failed[0].error.startswith("AppNotFoundError")
    assert harness.succeeded[0].action == "change default volume by -10%"
    assert harness.backend.get_default_volume().percent == 60.0


def test_run_forever_handles_capture_failure_and_raises_after_shutdown() -> None:
    harness = make_harness([SetDefaultVolumeAction(percent=20.0)])
    errors: list[BaseException] = []

    def run() -> None:
        try:
            harness.runtime.run_forever()
        except BaseException as exc:  # pragma: no cover - recorded for assertion
            errors.append(exc)

    thread = threading.Thread(target=run, name="runtime-test")
    thread.start()
    wait_until(lambda: harness.source.started)
    harness.source.fail("Microphone was unplugged")
    thread.join(timeout=3.0)

    assert not thread.is_alive()
    assert harness.source.started is False
    assert len(errors) == 1
    assert isinstance(errors[0], AudioCaptureError)
    assert str(errors[0]) == "Microphone was unplugged"
    assert len(harness.capture_failed) == 1

    # Components were unsubscribed during shutdown.
    harness.source.emit_amplitude(LOUD_AMPLITUDE)
    assert harness.triggers == []


def test_run_forever_stops_cleanly_on_keyboard_interrupt(monkeypatch) -> None:
    harness = make_harness([SetDefaultVolumeAction(percent=20.0)])

    def interrupted_wait(timeout: float | None = None) -> bool:
        raise KeyboardInterrupt

    # Simulate Ctrl+C arriving while the main loop is waiting.
    monkeypatch.setattr(harness.runtime._stop_event, "wait", interrupted_wait)

    harness.runtime.run_forever()

    assert harness.source.start_calls == 1
    assert harness.source.started is False
    assert harness.source.stop_calls == 1
    assert len(harness.capture_started) == 1
    assert len(harness.capture_stopped) == 1
    assert harness.capture_failed == []


class FailingStartSource:
    """AudioSource whose start() always fails."""

    def __init__(self) -> None:
        self.stop_calls = 0

    def start(self) -> CaptureInfo:
        raise AudioCaptureError("No input device available")

    def stop(self) -> None:
        self.stop_calls += 1


def test_failed_start_propagates_and_releases_resources() -> None:
    bus = EventBus()
    clock = FakeClock()
    backend = FakeVolumeBackend(default_volume=70.0)
    service = VolumeService(backend)
    dispatcher = ActionDispatcher(bus, service, clock, [SetDefaultVolumeAction(20.0)])
    meter = LevelMeter(bus, clock)
    policy = TriggerPolicy(bus, clock, threshold_dbfs=-25.0, cooldown_s=5.0)
    source = FailingStartSource()
    runtime = SoundTriggerRuntime(
        bus=bus,
        source=source,
        level_meter=meter,
        policy=policy,
        dispatcher=dispatcher,
    )
    triggers: list[TriggerFired] = []
    bus.subscribe(TriggerFired, triggers.append)

    with pytest.raises(AudioCaptureError, match="No input device available"):
        runtime.start()

    runtime.stop()
    runtime.stop()

    # Dispatcher was stopped again by stop(), and subscribers are detached.
    with pytest.raises(RuntimeError, match="cannot be restarted"):
        dispatcher.start()
    bus.publish(
        AudioBlockCaptured(
            samples=np.full(8, 0.5, dtype=np.float32), sample_rate_hz=48000, timestamp=0.0
        )
    )
    assert triggers == []
    assert source.stop_calls == 0


def test_build_actions_maps_all_configuration_types() -> None:
    actions = build_actions(
        [
            SetDefaultVolumeConfig(type="set_default_volume", percent=15.0),
            ChangeDefaultVolumeConfig(type="change_default_volume", delta_percent=-5.0),
            SetDefaultMutedConfig(type="set_default_muted", muted=False),
            SetAppVolumeConfig(type="set_app_volume", app="Spotify", percent=10.0),
            ChangeAppVolumeConfig(type="change_app_volume", app="firefox", delta_percent=12.5),
            SetAppMutedConfig(
                type="set_app_muted",
                app="Spotify",
                muted=True,
                delay_s=29.0,
            ),
        ],
    )

    assert [action.description for action in actions] == [
        "set default volume to 15%",
        "change default volume by -5%",
        "unmute default output",
        "set Spotify volume to 10%",
        "change firefox volume by +12.5%",
        "mute Spotify output",
    ]
    assert isinstance(actions[0], SetDefaultVolumeAction)
    assert isinstance(actions[1], ChangeDefaultVolumeAction)
    assert isinstance(actions[2], SetDefaultMutedAction)
    assert isinstance(actions[3], SetAppVolumeAction)
    assert isinstance(actions[4], ChangeAppVolumeAction)
    assert isinstance(actions[5], SetAppMutedAction)
    assert actions[2].muted is False
    assert actions[3].app == "Spotify"
    assert actions[4].delta_percent == 12.5
    assert actions[5].app == "Spotify"
    assert actions[5].muted is True
    assert actions[5].delay_s == 29.0


def test_compose_runtime_wires_configuration_without_touching_hardware() -> None:
    from dog_trainer.config import AppConfig

    config = AppConfig.model_validate(
        {
            "audio": {"device": "default", "block_ms": 25},
            "volume": {"backend": "auto"},
            "trigger": {"threshold_dbfs": -30.0, "cooldown_s": 2.0},
            "actions": [{"type": "set_default_volume", "percent": 20.0}],
        },
    )

    runtime = compose_runtime(config, backend_choice="fake", device=None)

    assert isinstance(runtime, SoundTriggerRuntime)
