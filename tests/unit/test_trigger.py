import math

import pytest

from dog_trainer.bus import EventBus
from dog_trainer.events import SoundLevelSampled, TriggerFired
from dog_trainer.trigger import TriggerPolicy
from tests.helpers import FakeClock


def make_policy(bus, clock, *, threshold=-25.0, cooldown=5.0):
    return TriggerPolicy(bus, clock, threshold_dbfs=threshold, cooldown_s=cooldown)


def publish_level(bus, clock, level_dbfs):
    bus.publish(SoundLevelSampled(level_dbfs=level_dbfs, timestamp=clock.now()))


@pytest.mark.parametrize("threshold", [-120.001, 0.001, math.nan, math.inf, -math.inf])
def test_rejects_invalid_threshold(threshold) -> None:
    with pytest.raises(ValueError, match="threshold_dbfs"):
        make_policy(EventBus(), FakeClock(), threshold=threshold)


@pytest.mark.parametrize("cooldown", [0.0, -1.0, math.nan, math.inf])
def test_rejects_invalid_cooldown(cooldown) -> None:
    with pytest.raises(ValueError, match="cooldown_s"):
        make_policy(EventBus(), FakeClock(), cooldown=cooldown)


def test_starts_armed_and_accepts_boundary_thresholds() -> None:
    bus = EventBus()
    clock = FakeClock()
    policy = make_policy(bus, clock, threshold=-120.0, cooldown=0.001)

    assert policy.armed is True
    assert policy is not None


def test_below_threshold_does_not_fire() -> None:
    bus = EventBus()
    clock = FakeClock()
    policy = make_policy(bus, clock)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    publish_level(bus, clock, -25.1)
    publish_level(bus, clock, -60.0)

    assert fired == []
    assert policy.armed is True


def test_level_equal_to_threshold_fires_with_event_details() -> None:
    bus = EventBus()
    clock = FakeClock(start=100.0)
    policy = make_policy(bus, clock)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    publish_level(bus, clock, -25.0)

    assert policy.armed is False
    assert len(fired) == 1
    assert fired[0].level_dbfs == -25.0
    assert fired[0].threshold_dbfs == -25.0
    assert fired[0].timestamp == 100.0


def test_fires_once_and_suppresses_during_cooldown() -> None:
    bus = EventBus()
    clock = FakeClock(start=0.0)
    policy = make_policy(bus, clock, cooldown=5.0)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    publish_level(bus, clock, -10.0)
    clock.set(0.5)
    publish_level(bus, clock, -5.0)
    clock.set(4.999)
    publish_level(bus, clock, -5.0)

    assert len(fired) == 1
    assert policy.armed is False


def test_rearms_exactly_at_cooldown_boundary_and_fires_if_still_loud() -> None:
    bus = EventBus()
    clock = FakeClock(start=0.0)
    policy = make_policy(bus, clock, cooldown=5.0)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    publish_level(bus, clock, -10.0)
    clock.set(4.999)
    publish_level(bus, clock, -5.0)
    clock.set(5.0)
    publish_level(bus, clock, -5.0)

    assert len(fired) == 2
    assert fired[1].timestamp == 5.0
    assert policy.armed is False


def test_quiet_samples_do_not_reset_or_rearm_early() -> None:
    bus = EventBus()
    clock = FakeClock(start=0.0)
    policy = make_policy(bus, clock, cooldown=5.0)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    publish_level(bus, clock, -10.0)
    clock.set(2.0)
    publish_level(bus, clock, -100.0)
    clock.set(5.0)
    publish_level(bus, clock, -100.0)

    assert policy.armed is True
    assert len(fired) == 1

    clock.set(6.0)
    publish_level(bus, clock, -10.0)
    assert len(fired) == 2


def test_continuous_loud_sound_retriggers_once_per_cooldown() -> None:
    bus = EventBus()
    clock = FakeClock(start=0.0)
    policy = make_policy(bus, clock, cooldown=2.0)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    for step in range(14):
        clock.set(step * 0.5)
        publish_level(bus, clock, -5.0)

    # Samples at t = 0, 2, 4, 6 seconds fire; all others are inside a cooldown.
    assert [event.timestamp for event in fired] == [0.0, 2.0, 4.0, 6.0]


def test_armed_property_only_updates_when_a_sample_arrives() -> None:
    bus = EventBus()
    clock = FakeClock(start=0.0)
    policy = make_policy(bus, clock, cooldown=5.0)
    bus.subscribe(TriggerFired, lambda _event: None)

    publish_level(bus, clock, -10.0)
    clock.set(10.0)
    assert policy.armed is False

    publish_level(bus, clock, -100.0)
    assert policy.armed is True


def test_close_unsubscribes_and_is_idempotent() -> None:
    bus = EventBus()
    clock = FakeClock()
    policy = make_policy(bus, clock)
    fired: list[TriggerFired] = []
    bus.subscribe(TriggerFired, fired.append)

    policy.close()
    policy.close()
    publish_level(bus, clock, 0.0)

    assert fired == []
