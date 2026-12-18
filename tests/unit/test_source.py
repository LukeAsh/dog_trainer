import queue
import threading

import numpy as np
import pytest

from dog_trainer.audio.errors import AudioCaptureError
from dog_trainer.audio.source import SoundDeviceSource, mix_to_mono
from dog_trainer.bus import EventBus
from dog_trainer.events import AudioBlockCaptured, CaptureFailed, CaptureStarted, CaptureStopped
from tests.fakes import FakeInputStream, FakeSoundDeviceModule, device_info
from tests.helpers import FakeClock, wait_until


def make_module(**kwargs) -> FakeSoundDeviceModule:
    return FakeSoundDeviceModule(
        [
            device_info(0, "Built-in Microphone", inputs=2),
            device_info(1, "USB Microphone", inputs=1),
            device_info(2, "Output Only", inputs=0, outputs=2),
        ],
        **kwargs,
    )


def make_source(
    module: FakeSoundDeviceModule,
    *,
    device: str | int | None = None,
    block_ms: float = 50.0,
    queue_blocks: int = 8,
) -> tuple[EventBus, FakeClock, SoundDeviceSource, dict[str, object]]:
    bus = EventBus()
    clock = FakeClock(start=100.0)
    source = SoundDeviceSource(
        bus,
        clock,
        device=device,
        block_ms=block_ms,
        queue_blocks=queue_blocks,
    )
    events: dict[str, object] = {
        "started": [],
        "stopped": [],
        "failed": [],
        "blocks": [],
    }
    bus.subscribe(CaptureStarted, events["started"].append)  # type: ignore[union-attr]
    bus.subscribe(CaptureStopped, events["stopped"].append)  # type: ignore[union-attr]
    bus.subscribe(CaptureFailed, events["failed"].append)  # type: ignore[union-attr]
    bus.subscribe(AudioBlockCaptured, events["blocks"].append)  # type: ignore[union-attr]
    module_module = module
    import dog_trainer.audio.source as source_module

    source_module.load_sounddevice = lambda: module_module  # type: ignore[assignment]
    return bus, clock, source, events


@pytest.fixture(autouse=True)
def restore_load_sounddevice():
    import dog_trainer.audio.source as source_module

    original = source_module.load_sounddevice
    yield
    source_module.load_sounddevice = original


# --- mix_to_mono -----------------------------------------------------------


def test_mix_to_mono_copies_one_dimensional_input() -> None:
    data = np.array([0.1, -0.2], dtype=np.float32)
    result = mix_to_mono(data)

    assert result.dtype == np.float32
    assert result is not data
    data[0] = 1.0
    assert result[0] == pytest.approx(0.1)


def test_mix_to_mono_averages_stereo_channels() -> None:
    stereo = np.array([[1.0, 0.0], [0.5, 0.5], [-1.0, -0.5]], dtype=np.float32)

    result = mix_to_mono(stereo)

    assert result == pytest.approx(np.array([0.5, 0.5, -0.75], dtype=np.float32))


def test_mix_to_mono_handles_single_channel_2d() -> None:
    mono = np.array([[0.25], [-0.5]], dtype=np.float32)

    result = mix_to_mono(mono)

    assert result.shape == (2,)
    assert result == pytest.approx(np.array([0.25, -0.5], dtype=np.float32))


@pytest.mark.parametrize(
    "shape",
    [(2, 2, 2), (2, 0)],
)
def test_mix_to_mono_rejects_invalid_shapes(shape) -> None:
    with pytest.raises(ValueError):
        mix_to_mono(np.zeros(shape, dtype=np.float32))


# --- construction and lifecycle -------------------------------------------


@pytest.mark.parametrize("block_ms", [0.0, -5.0, float("nan"), float("inf")])
def test_rejects_invalid_block_ms(block_ms: float) -> None:
    with pytest.raises(ValueError, match="block_ms"):
        SoundDeviceSource(EventBus(), FakeClock(), block_ms=block_ms)


def test_rejects_non_positive_queue_blocks() -> None:
    with pytest.raises(ValueError, match="queue_blocks"):
        SoundDeviceSource(EventBus(), FakeClock(), queue_blocks=0)


def test_start_opens_default_input_as_mono_and_publishes_start() -> None:
    module = make_module()
    bus, _clock, source, events = make_source(module)

    info = source.start()

    assert info.device_index == 0
    assert info.device_name == "Built-in Microphone"
    assert info.sample_rate_hz == 48000
    assert info.block_frames == 2400
    assert info.opened_channels == 1
    assert len(module.streams) == 1
    stream = module.streams[0]
    assert stream.started is True
    assert stream.kwargs["device"] == 0
    assert stream.kwargs["channels"] == 1
    assert stream.kwargs["blocksize"] == 2400
    assert stream.kwargs["dtype"] == "float32"
    started = events["started"]
    assert len(started) == 1
    assert started[0].device == "Built-in Microphone"
    assert started[0].channels == 1
    assert started[0].timestamp == 100.0

    source.stop()
    assert stream.started is False
    assert stream.closed is True
    assert len(events["stopped"]) == 1
    assert events["stopped"][0].timestamp == 100.0


def test_start_falls_back_to_full_channel_width_when_mono_open_fails() -> None:
    module = make_module(fail_open_channels=(1,))
    _bus, _clock, source, _events = make_source(module)

    info = source.start()
    try:
        assert info.opened_channels == 2
        assert [attempt["channels"] for attempt in module.attempts] == [1, 2]
        assert module.streams[0].kwargs["channels"] == 2
    finally:
        source.stop()


def test_start_reports_error_if_stream_cannot_be_opened() -> None:
    module = make_module(fail_open_channels=(1, 2))
    _bus, _clock, source, _events = make_source(module)

    with pytest.raises(AudioCaptureError, match="Could not open input device"):
        source.start()

    source.stop()  # idempotent after failed start
    module.fail_open_channels.clear()
    info = source.start()
    try:
        assert info.opened_channels == 1
    finally:
        source.stop()


def test_select_device_by_name_and_use_custom_block_ms() -> None:
    module = make_module()
    _bus, _clock, source, _events = make_source(module, device="usb", block_ms=25.0)

    info = source.start()
    try:
        assert info.device_index == 1
        assert info.opened_channels == 1
        assert info.block_frames == 1200  # 48000 * 0.025
        assert module.streams[0].kwargs["device"] == 1
    finally:
        source.stop()


def test_start_publishes_blocks_from_callback_worker() -> None:
    module = make_module()
    bus = EventBus()
    clock = FakeClock(start=5.0)
    blocks: list[AudioBlockCaptured] = []
    bus.subscribe(AudioBlockCaptured, blocks.append)
    import dog_trainer.audio.source as source_module

    original = source_module.load_sounddevice
    source_module.load_sounddevice = lambda: module  # type: ignore[assignment]
    try:
        source = SoundDeviceSource(bus, clock, block_ms=50.0)
        source.start()
        stream = module.streams[0]
        stream.emit(np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))
        wait_until(lambda: len(blocks) == 1)
        assert blocks[0].samples == pytest.approx(np.array([0.5, 0.5], dtype=np.float32))
        assert blocks[0].sample_rate_hz == 48000
        assert blocks[0].timestamp == 5.0
        source.stop()
    finally:
        source_module.load_sounddevice = original
        source.stop()  # type: ignore[possibly-undefined]


def test_start_twice_is_rejected_until_stopped() -> None:
    module = make_module()
    _bus, _clock, source, _events = make_source(module)

    source.start()
    try:
        with pytest.raises(AudioCaptureError, match="already running"):
            source.start()
    finally:
        source.stop()

    source.start()
    source.stop()


def test_stream_start_failure_cleans_up_and_allows_retry() -> None:
    module = make_module(fail_start=True)
    _bus, _clock, source, _events = make_source(module)

    with pytest.raises(AudioCaptureError, match="Could not start input device"):
        source.start()

    assert module.streams[0].closed is True
    module.fail_start = False
    source.start()
    try:
        assert module.streams[1].started is True
    finally:
        source.stop()


def test_callback_drops_oldest_block_when_queue_is_full() -> None:
    module = make_module()
    bus = EventBus()
    blocks: list[AudioBlockCaptured] = []
    bus.subscribe(AudioBlockCaptured, blocks.append)
    import dog_trainer.audio.source as source_module

    original = source_module.load_sounddevice
    source_module.load_sounddevice = lambda: module  # type: ignore[assignment]
    source = SoundDeviceSource(bus, FakeClock(), queue_blocks=1)
    try:
        # Replace the worker's queue with a full one before invoking callback
        # directly, so we test the drop policy without racing the worker.
        source._queue = queue.Queue(maxsize=1)  # noqa: SLF001
        source._queue.put(np.array([0.0], dtype=np.float32))  # noqa: SLF001
        source._callback(np.array([[1.0, 1.0]], dtype=np.float32), 1, None, None)  # noqa: SLF001
        assert source._dropped_blocks == 1  # noqa: SLF001
        retained = source._queue.get_nowait()  # noqa: SLF001
        assert retained == pytest.approx(np.array([1.0], dtype=np.float32))
    finally:
        source_module.load_sounddevice = original


def test_callback_ignores_malformed_block_and_status_is_counted() -> None:
    module = make_module()
    _bus, _clock, source, _events = make_source(module)
    source.start()
    try:
        stream = module.streams[0]
        source._callback(np.zeros((2, 2, 2), dtype=np.float32), 2, None, "overflow")  # noqa: SLF001
        assert source._status_flags == 1  # noqa: SLF001
    finally:
        source.stop()


def test_finished_callback_publishes_capture_failed_when_not_stopping() -> None:
    module = make_module()
    _bus, _clock, source, events = make_source(module)
    source.start()
    try:
        module.streams[0].finish()
        failed = events["failed"]
        assert len(failed) == 1
        assert failed[0].error == "Audio input stream stopped unexpectedly"
        assert failed[0].timestamp == 100.0
    finally:
        source.stop()


def test_stream_stopping_during_shutdown_does_not_publish_failure() -> None:
    module = make_module()
    _bus, clock, source, events = make_source(module)
    source.start()
    stream = module.streams[0]

    # Simulate PortAudio reporting inactivity after stop() began.
    source._stopping = True  # noqa: SLF001
    stream.finish()
    source.stop()

    assert events["failed"] == []
    assert len(events["stopped"]) == 1
    assert events["stopped"][0].timestamp == clock.now()


def test_source_can_restart_after_stop() -> None:
    module = make_module()
    _bus, _clock, source, events = make_source(module)

    source.start()
    source.stop()
    source.start()
    try:
        assert len(module.streams) == 2
        assert len(events["started"]) == 2
    finally:
        source.stop()
    assert len(events["stopped"]) == 2


def test_callback_from_other_thread_can_enqueue() -> None:
    module = make_module()
    bus = EventBus()
    blocks: list[AudioBlockCaptured] = []
    bus.subscribe(AudioBlockCaptured, blocks.append)
    import dog_trainer.audio.source as source_module

    original = source_module.load_sounddevice
    source_module.load_sounddevice = lambda: module  # type: ignore[assignment]
    source = SoundDeviceSource(bus, FakeClock(), block_ms=20.0)
    try:
        source.start()
        stream = module.streams[0]

        def emit() -> None:
            stream.emit(np.array([0.25, 0.25], dtype=np.float32))

        threads = [threading.Thread(target=emit) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        wait_until(lambda: len(blocks) == 3)
        assert all(block.samples.shape == (2,) for block in blocks)
    finally:
        source.stop()
        source_module.load_sounddevice = original
