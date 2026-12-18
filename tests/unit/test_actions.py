import threading

import pytest

from dog_trainer.actions.dispatcher import ActionDispatcher
from dog_trainer.actions.volume import (
    ChangeAppVolumeAction,
    ChangeDefaultVolumeAction,
    SetAppMutedAction,
    SetAppVolumeAction,
    SetDefaultMutedAction,
    SetDefaultVolumeAction,
)
from dog_trainer.bus import EventBus
from dog_trainer.events import ActionFailed, ActionSucceeded, TriggerFired
from dog_trainer.volume.fake import FakeVolumeBackend
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.service import VolumeService
from tests.helpers import FakeClock, wait_until


def make_service() -> tuple[FakeVolumeBackend, VolumeService]:
    backend = FakeVolumeBackend(
        default_volume=50.0,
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
    return backend, VolumeService(backend)


def trigger(timestamp: float = 1.0) -> TriggerFired:
    return TriggerFired(level_dbfs=-10.0, threshold_dbfs=-25.0, timestamp=timestamp)


class RecordingAction:
    def __init__(
        self,
        name: str,
        calls: list[str] | None = None,
        *,
        entered: threading.Event | None = None,
        gate: threading.Event | None = None,
        error: Exception | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self.name = name
        self.calls = calls
        self.entered = entered
        self.gate = gate
        self.error = error
        self.delay_s = delay_s
        self.threads: list[str] = []

    @property
    def description(self) -> str:
        return self.name

    def execute(self, volumes: VolumeService) -> None:
        self.threads.append(threading.current_thread().name)
        if self.calls is not None:
            self.calls.append(self.name)
        if self.entered is not None:
            self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(timeout=3.0), "test gate was never released"
        if self.error is not None:
            raise self.error


# --- individual actions ----------------------------------------------------


def test_set_default_volume_action() -> None:
    backend, service = make_service()
    action = SetDefaultVolumeAction(percent=25.0)

    assert action.description == "set default volume to 25%"
    action.execute(service)

    assert backend.get_default_volume().percent == 25.0


def test_change_default_volume_action() -> None:
    backend, service = make_service()
    action = ChangeDefaultVolumeAction(delta_percent=-10.0)

    assert action.description == "change default volume by -10%"
    action.execute(service)

    assert backend.get_default_volume().percent == 40.0


def test_set_default_muted_action() -> None:
    backend, service = make_service()
    mute = SetDefaultMutedAction(muted=True)
    unmute = SetDefaultMutedAction(muted=False)

    assert mute.description == "mute default output"
    assert unmute.description == "unmute default output"

    mute.execute(service)
    assert backend.get_default_volume().muted is True
    unmute.execute(service)
    assert backend.get_default_volume().muted is False


def test_set_app_volume_action() -> None:
    backend, service = make_service()
    action = SetAppVolumeAction(app="Spotify", percent=30.0)

    assert action.description == "set Spotify volume to 30%"
    action.execute(service)

    assert backend.list_apps()[0].volume.percent == 30.0


def test_change_app_volume_action() -> None:
    backend, service = make_service()
    action = ChangeAppVolumeAction(app="Spotify", delta_percent=-15.0)

    assert action.description == "change Spotify volume by -15%"
    action.execute(service)

    assert backend.list_apps()[0].volume.percent == 65.0


def test_set_app_muted_action() -> None:
    backend, service = make_service()
    mute = SetAppMutedAction(app="Spotify", muted=True)
    unmute = SetAppMutedAction(app="Spotify", muted=False)

    assert mute.description == "mute Spotify output"
    assert unmute.description == "unmute Spotify output"

    mute.execute(service)
    assert backend.list_apps()[0].volume.muted is True
    unmute.execute(service)
    assert backend.list_apps()[0].volume.muted is False


# --- dispatcher -------------------------------------------------------------


def test_trigger_runs_actions_on_worker_and_publishes_outcomes() -> None:
    bus = EventBus()
    clock = FakeClock(start=10.0)
    backend, service = make_service()
    succeeded: list[ActionSucceeded] = []
    failed: list[ActionFailed] = []
    bus.subscribe(ActionSucceeded, succeeded.append)
    bus.subscribe(ActionFailed, failed.append)
    actions = [
        SetDefaultVolumeAction(percent=20.0),
        ChangeAppVolumeAction(app="Spotify", delta_percent=-15.0),
    ]
    dispatcher = ActionDispatcher(bus, service, clock, actions)

    # Triggers before start are not observed.
    bus.publish(trigger())
    assert backend.get_default_volume().percent == 50.0

    dispatcher.start()
    try:
        bus.publish(trigger())
        wait_until(lambda: len(succeeded) == 2)
    finally:
        dispatcher.stop()

    assert backend.get_default_volume().percent == 20.0
    assert backend.list_apps()[0].volume.percent == 65.0
    assert failed == []
    assert [event.action for event in succeeded] == [
        "set default volume to 20%",
        "change Spotify volume by -15%",
    ]
    assert [event.timestamp for event in succeeded] == [10.0, 10.0]


def test_action_delay_waits_before_executing_and_shifts_timestamps() -> None:
    bus = EventBus()
    clock = FakeClock(start=10.0)
    backend, service = make_service()
    succeeded: list[ActionSucceeded] = []
    bus.subscribe(ActionSucceeded, succeeded.append)
    actions = [
        SetDefaultMutedAction(muted=False),
        SetDefaultVolumeAction(percent=100.0),
        SetDefaultMutedAction(muted=True, delay_s=29.0),
    ]
    dispatcher = ActionDispatcher(bus, service, clock, actions)

    dispatcher.start()
    try:
        bus.publish(trigger())
        wait_until(lambda: len(succeeded) == 3)
    finally:
        dispatcher.stop()

    assert clock.sleeps == [29.0]
    assert clock.now() == 39.0
    assert [event.timestamp for event in succeeded] == [10.0, 10.0, 39.0]
    assert [event.action for event in succeeded] == [
        "unmute default output",
        "set default volume to 100%",
        "mute default output",
    ]
    assert backend.get_default_volume() == VolumeState(percent=100.0, muted=True)


def test_actions_execute_on_a_non_publisher_thread_in_order() -> None:
    bus = EventBus()
    calls: list[str] = []
    actions = [RecordingAction("first", calls), RecordingAction("second", calls)]
    dispatcher = ActionDispatcher(bus, make_service()[1], FakeClock(), actions)

    dispatcher.start()
    try:
        bus.publish(trigger())
        bus.publish(trigger())
        wait_until(lambda: len(calls) == 4)
    finally:
        dispatcher.stop()

    assert calls == ["first", "second", "first", "second"]
    publisher_thread = threading.current_thread().name
    assert all(thread != publisher_thread for action in actions for thread in action.threads)
    assert actions[0].threads == actions[1].threads
    assert len(set(actions[0].threads)) == 1


def test_failure_does_not_prevent_remaining_actions() -> None:
    bus = EventBus()
    clock = FakeClock(start=5.0)
    backend, service = make_service()
    succeeded: list[ActionSucceeded] = []
    failed: list[ActionFailed] = []
    bus.subscribe(ActionSucceeded, succeeded.append)
    bus.subscribe(ActionFailed, failed.append)
    actions = [
        SetAppVolumeAction(app="Missing", percent=10.0),
        SetDefaultVolumeAction(percent=20.0),
        ChangeDefaultVolumeAction(delta_percent=-5.0),
    ]
    dispatcher = ActionDispatcher(bus, service, clock, actions)

    dispatcher.start()
    try:
        bus.publish(trigger())
        wait_until(lambda: len(succeeded) + len(failed) == 3)
    finally:
        dispatcher.stop()

    assert len(failed) == 1
    assert failed[0].action == "set Missing volume to 10%"
    assert failed[0].error.startswith("AppNotFoundError: ")
    assert failed[0].timestamp == 5.0
    assert [event.action for event in succeeded] == [
        "set default volume to 20%",
        "change default volume by -5%",
    ]
    assert backend.get_default_volume().percent == 15.0


def test_unexpected_exception_is_reported_with_type_name() -> None:
    bus = EventBus()
    failed: list[ActionFailed] = []
    bus.subscribe(ActionFailed, failed.append)
    action = RecordingAction("explode", error=RuntimeError("backend unavailable"))
    dispatcher = ActionDispatcher(bus, make_service()[1], FakeClock(), [action])

    dispatcher.start()
    try:
        bus.publish(trigger())
        wait_until(lambda: len(failed) == 1)
    finally:
        dispatcher.stop()

    assert failed[0].action == "explode"
    assert failed[0].error == "RuntimeError: backend unavailable"


def test_stop_drains_already_queued_jobs() -> None:
    bus = EventBus()
    service = make_service()[1]
    entered = threading.Event()
    gate = threading.Event()
    calls: list[str] = []
    blocking = RecordingAction("blocking", calls, entered=entered, gate=gate)
    second = RecordingAction("second", calls)
    dispatcher = ActionDispatcher(bus, service, FakeClock(), [blocking, second])

    dispatcher.start()
    try:
        bus.publish(trigger())
        assert entered.wait(timeout=2.0)
        bus.publish(trigger())  # queued behind the blocking job
        gate.set()
        dispatcher.stop(timeout=3.0)
    finally:
        gate.set()
        dispatcher.stop(timeout=3.0)

    assert calls == ["blocking", "second", "blocking", "second"]


def test_stop_before_start_is_safe_and_prevents_later_start() -> None:
    bus = EventBus()
    calls: list[str] = []
    dispatcher = ActionDispatcher(
        bus,
        make_service()[1],
        FakeClock(),
        [RecordingAction("act", calls)],
    )

    dispatcher.stop()  # safe before start
    dispatcher.stop()

    with pytest.raises(RuntimeError, match="cannot be restarted"):
        dispatcher.start()
    bus.publish(trigger())
    assert calls == []


def test_stop_is_idempotent_prevents_restart_and_ignores_later_triggers() -> None:
    bus = EventBus()
    calls: list[str] = []
    dispatcher = ActionDispatcher(
        bus,
        make_service()[1],
        FakeClock(),
        [RecordingAction("act", calls)],
    )

    dispatcher.start()
    dispatcher.stop()
    dispatcher.stop()

    with pytest.raises(RuntimeError, match="cannot be restarted"):
        dispatcher.start()

    bus.publish(trigger())
    assert calls == []
