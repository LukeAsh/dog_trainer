import math

import numpy as np
import pytest

from dog_trainer.audio.level import SILENCE_FLOOR_DBFS, LevelMeter, rms_dbfs
from dog_trainer.bus import EventBus
from dog_trainer.events import AudioBlockCaptured, SoundLevelSampled
from tests.helpers import FakeClock


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        (np.array([0.0, 0.0, 0.0], dtype=np.float32), -120.0),
        (np.array([1.0, -1.0, 1.0, -1.0], dtype=np.float32), 0.0),
        (np.full(8, 0.5, dtype=np.float32), 20.0 * math.log10(0.5)),
        (np.array([0.1, -0.1, 0.1, -0.1], dtype=np.float32), -20.0),
    ],
)
def test_rms_dbfs_matches_known_levels(samples, expected) -> None:
    assert rms_dbfs(samples) == pytest.approx(expected, abs=1e-6)


def test_rms_dbfs_of_sine_wave_uses_rms_not_peak() -> None:
    amplitude = 0.5
    t = np.arange(4800, dtype=np.float64) / 48000.0
    samples = (amplitude * np.sin(2.0 * math.pi * 1000.0 * t)).astype(np.float32)

    # RMS of a sine with amplitude A is A / sqrt(2).
    expected = 20.0 * math.log10(amplitude / math.sqrt(2.0))
    assert rms_dbfs(samples) == pytest.approx(expected, abs=0.01)


def test_rms_dbfs_accepts_float64_and_is_absolute() -> None:
    samples = np.array([-0.25, 0.25], dtype=np.float64)
    assert rms_dbfs(samples) == pytest.approx(20.0 * math.log10(0.25))


def test_rms_dbfs_empty_and_silent_inputs_use_floor() -> None:
    empty = np.array([], dtype=np.float32)
    assert rms_dbfs(empty) == SILENCE_FLOOR_DBFS
    assert rms_dbfs(empty, floor_dbfs=-60.0) == -60.0

    almost_silent = np.array([1e-9], dtype=np.float32)
    assert rms_dbfs(almost_silent) == SILENCE_FLOOR_DBFS


def test_rms_dbfs_respects_custom_floor() -> None:
    samples = np.full(4, 0.001, dtype=np.float32)
    assert rms_dbfs(samples, floor_dbfs=-30.0) == -30.0


def test_level_meter_publishes_sample_with_clock_timestamp() -> None:
    bus = EventBus()
    clock = FakeClock(start=12.5)
    LevelMeter(bus, clock)
    samples: list[SoundLevelSampled] = []
    bus.subscribe(SoundLevelSampled, samples.append)

    block = np.full(16, 0.1, dtype=np.float32)
    bus.publish(AudioBlockCaptured(samples=block, sample_rate_hz=48000, timestamp=10.0))
    clock.advance(0.05)
    bus.publish(
        AudioBlockCaptured(
            samples=np.zeros(16, dtype=np.float32), sample_rate_hz=48000, timestamp=11.0
        )
    )

    assert len(samples) == 2
    assert samples[0].level_dbfs == pytest.approx(-20.0, abs=1e-5)
    assert samples[0].timestamp == 12.5
    assert samples[1].level_dbfs == SILENCE_FLOOR_DBFS
    assert samples[1].timestamp == pytest.approx(12.55)


def test_level_meter_close_unsubscribes_and_is_idempotent() -> None:
    bus = EventBus()
    meter = LevelMeter(bus, FakeClock())
    samples: list[SoundLevelSampled] = []
    bus.subscribe(SoundLevelSampled, samples.append)

    meter.close()
    meter.close()
    bus.publish(
        AudioBlockCaptured(
            samples=np.ones(4, dtype=np.float32), sample_rate_hz=48000, timestamp=0.0
        )
    )

    assert samples == []
