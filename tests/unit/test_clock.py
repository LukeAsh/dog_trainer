import dog_trainer.clock as clock_module
from dog_trainer.clock import MonotonicClock


def test_monotonic_clock_now_uses_time_monotonic(monkeypatch) -> None:
    monkeypatch.setattr(clock_module.time, "monotonic", lambda: 123.5)

    assert MonotonicClock().now() == 123.5


def test_monotonic_clock_sleep_skips_non_positive_values(monkeypatch) -> None:
    calls: list[float] = []
    monkeypatch.setattr(clock_module.time, "sleep", calls.append)
    clock = MonotonicClock()

    clock.sleep(0.0)
    clock.sleep(-1.0)
    assert calls == []

    clock.sleep(2.5)
    assert calls == [2.5]
