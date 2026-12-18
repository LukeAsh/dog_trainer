"""Optional end-to-end checks against real OS audio facilities.

These tests are skipped unless ``DOG_TRAINER_RUN_INTEGRATION=1`` is set. They
only read state or use the application itself; they never move the user's
volume away from its current level.
"""

from __future__ import annotations

import os
import sys
import time

import pytest

from dog_trainer.audio.devices import list_input_devices, load_sounddevice
from dog_trainer.audio.errors import AudioCaptureError
from dog_trainer.audio.level import LevelMeter
from dog_trainer.audio.source import SoundDeviceSource
from dog_trainer.bus import EventBus
from dog_trainer.clock import MonotonicClock
from dog_trainer.events import SoundLevelSampled
from dog_trainer.volume.backend import create_backend
from dog_trainer.volume.errors import VolumeError
from dog_trainer.volume.service import VolumeService

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("DOG_TRAINER_RUN_INTEGRATION") != "1",
        reason="set DOG_TRAINER_RUN_INTEGRATION=1 to run real-audio integration tests",
    ),
]


def test_default_volume_backend_reads_current_state() -> None:
    try:
        service = VolumeService(create_backend("auto"))
        state = service.get_default_volume()
        apps = service.list_apps()
    except VolumeError as exc:
        pytest.skip(f"volume backend unavailable: {exc}")

    assert 0.0 <= state.percent <= 100.0
    assert isinstance(state.muted, bool)
    assert all(0.0 <= app.volume.percent <= 100.0 for app in apps)


def test_pactl_backend_roundtrips_current_volume_on_linux() -> None:
    if sys.platform != "linux":
        pytest.skip("Linux pactl integration test")
    try:
        service = VolumeService(create_backend("pactl"))
        before = service.get_default_volume()
    except VolumeError as exc:
        pytest.skip(f"pactl unavailable: {exc}")

    service.set_default_volume(before.percent)
    after = service.get_default_volume()
    assert after.percent == pytest.approx(before.percent, abs=1.0)
    assert after.muted is before.muted


def test_default_microphone_reports_levels() -> None:
    try:
        devices = list_input_devices()
        if not any(device.is_default for device in devices):
            pytest.skip("no default input device")
        load_sounddevice()
    except AudioCaptureError as exc:
        pytest.skip(f"audio capture unavailable: {exc}")

    bus = EventBus()
    clock = MonotonicClock()
    meter = LevelMeter(bus, clock)
    source = SoundDeviceSource(bus, clock, block_ms=50)
    levels: list[SoundLevelSampled] = []
    bus.subscribe(SoundLevelSampled, levels.append)

    source.start()
    try:
        deadline = time.monotonic() + 3.0
        while not levels and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        source.stop()
        meter.close()

    assert levels, "expected at least one sound level sample from the microphone"
    assert all(-120.0 <= sample.level_dbfs <= 0.0 for sample in levels)
