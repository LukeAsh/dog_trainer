"""Background microphone capture publishing mono audio blocks."""

from __future__ import annotations

import contextlib
import logging
import math
import queue
import threading
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from dog_trainer.audio.devices import load_sounddevice, resolve_input_device
from dog_trainer.audio.errors import AudioCaptureError
from dog_trainer.bus import EventBus
from dog_trainer.clock import Clock
from dog_trainer.events import AudioBlockCaptured, CaptureFailed, CaptureStarted, CaptureStopped

logger = logging.getLogger(__name__)

DEFAULT_QUEUE_BLOCKS = 8
WORKER_JOIN_TIMEOUT_S = 5.0


@dataclass(frozen=True, slots=True)
class CaptureInfo:
    """Details of a started capture source."""

    device_index: int | None
    device_name: str
    sample_rate_hz: int
    opened_channels: int
    block_frames: int


class AudioSource(Protocol):
    """A source of audio blocks, normally :class:`SoundDeviceSource`."""

    def start(self) -> CaptureInfo:
        """Start capturing and publish :class:`CaptureStarted`."""
        ...

    def stop(self) -> None:
        """Stop capturing, wait for the worker, and publish :class:`CaptureStopped`."""
        ...


def mix_to_mono(indata: NDArray[np.float32]) -> NDArray[np.float32]:
    """Return an owned mono float32 copy of a captured block.

    One-dimensional input is copied as-is. Multi-channel input is averaged
    across channels after copying out of PortAudio's reused buffer.
    """
    data = np.asarray(indata, dtype=np.float32)
    if data.ndim == 1:
        return np.array(data, dtype=np.float32, copy=True)
    if data.ndim != 2:
        raise ValueError(f"expected a 1-D or 2-D audio block, got shape {data.shape}")
    if data.shape[1] == 1:
        return np.array(data[:, 0], dtype=np.float32, copy=True)
    if data.shape[1] == 0:
        raise ValueError("audio block has no channels")
    return np.array(data.mean(axis=1, dtype=np.float32), dtype=np.float32, copy=True)


class SoundDeviceSource:
    """Capture microphone audio through sounddevice on a background thread.

    The PortAudio callback only copies/downmixes the block into a bounded
    queue; a separate worker publishes :class:`AudioBlockCaptured` events.
    When the queue is full the oldest block is discarded so slow subscribers
    can never block the real-time audio callback.
    """

    def __init__(
        self,
        bus: EventBus,
        clock: Clock,
        *,
        device: str | int | None = None,
        block_ms: float = 50.0,
        queue_blocks: int = DEFAULT_QUEUE_BLOCKS,
    ) -> None:
        if not math.isfinite(block_ms) or block_ms <= 0.0:
            raise ValueError(f"block_ms must be greater than 0, got {block_ms!r}")
        if queue_blocks < 1:
            raise ValueError(f"queue_blocks must be at least 1, got {queue_blocks!r}")
        self._bus = bus
        self._clock = clock
        self._device = device
        self._block_ms = block_ms
        self._queue_blocks = queue_blocks

        self._queue: queue.Queue[NDArray[np.float32] | None] | None = None
        self._stream: Any | None = None
        self._thread: threading.Thread | None = None
        self._sample_rate_hz = 0
        self._stopping = False
        self._dropped_blocks = 0
        self._status_flags = 0

    def start(self) -> CaptureInfo:
        """Open the selected (or default) input, start streaming, and publish start."""
        if self._thread is not None or self._stream is not None:
            raise AudioCaptureError("Audio capture is already running")

        sd = load_sounddevice()
        resolved = resolve_input_device(self._device, sd_module=sd)
        sample_rate = max(1, round(resolved.default_sample_rate_hz))
        block_frames = max(1, round(sample_rate * self._block_ms / 1000.0))

        self._queue = queue.Queue(maxsize=self._queue_blocks)
        self._sample_rate_hz = sample_rate
        self._stopping = False
        self._dropped_blocks = 0
        self._status_flags = 0

        try:
            stream, opened_channels = self._open_stream(
                sd,
                resolved.index if resolved.index is not None else self._device,
                sample_rate,
                block_frames,
                resolved.max_input_channels,
                resolved.name,
            )
        except Exception:
            self._queue = None
            raise

        worker = threading.Thread(
            target=self._worker,
            name="dog-trainer-capture",
            daemon=True,
        )
        self._stream = stream
        self._thread = worker
        worker.start()
        try:
            stream.start()
        except Exception as exc:
            self._stopping = True
            with contextlib.suppress(Exception):
                stream.close()
            self._stop_worker()
            self._stream = None
            self._queue = None
            raise AudioCaptureError(
                f"Could not start input device {resolved.name!r}: {exc}",
            ) from exc

        info = CaptureInfo(
            device_index=resolved.index,
            device_name=resolved.name,
            sample_rate_hz=sample_rate,
            opened_channels=opened_channels,
            block_frames=block_frames,
        )
        logger.info(
            "Capturing from %r at %d Hz (%d channel(s) opened, %d frames per block)",
            resolved.name,
            sample_rate,
            opened_channels,
            block_frames,
        )
        self._bus.publish(
            CaptureStarted(
                device=resolved.name,
                sample_rate_hz=sample_rate,
                channels=opened_channels,
                timestamp=self._clock.now(),
            ),
        )
        return info

    def _open_stream(
        self,
        sd: Any,
        device_selector: str | int | None,
        sample_rate: int,
        block_frames: int,
        max_channels: int,
        device_name: str,
    ) -> tuple[Any, int]:
        """Open an input stream, preferring mono and falling back to full width."""
        channel_candidates = [1]
        if max_channels > 1:
            channel_candidates.append(max_channels)

        last_error: Exception | None = None
        for channels in channel_candidates:
            try:
                stream = sd.InputStream(
                    device=device_selector,
                    channels=channels,
                    samplerate=sample_rate,
                    blocksize=block_frames,
                    dtype="float32",
                    callback=self._callback,
                    finished_callback=self._on_finished,
                )
            except Exception as exc:
                last_error = exc
                logger.debug(
                    "Could not open input device %r with %d channel(s): %s",
                    device_name,
                    channels,
                    exc,
                )
                continue
            return stream, channels

        raise AudioCaptureError(
            f"Could not open input device {device_name!r}: {last_error}",
        ) from last_error

    def _callback(
        self,
        indata: NDArray[np.float32],
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        """PortAudio callback: copy the block and enqueue it without blocking."""
        del frames, time_info
        if status:
            self._status_flags += 1
        block_queue = self._queue
        if block_queue is None:
            return
        try:
            mono = mix_to_mono(indata)
        except ValueError as exc:
            logger.debug("Ignoring malformed audio block: %s", exc)
            return
        try:
            block_queue.put_nowait(mono)
        except queue.Full:
            self._dropped_blocks += 1
            with contextlib.suppress(queue.Empty):
                block_queue.get_nowait()
            with contextlib.suppress(queue.Full):
                block_queue.put_nowait(mono)

    def _on_finished(self) -> None:
        """Handle PortAudio reporting that the stream became inactive."""
        if self._stopping:
            return
        message = "Audio input stream stopped unexpectedly"
        logger.error(message)
        self._bus.publish(CaptureFailed(error=message, timestamp=self._clock.now()))

    def _worker(self) -> None:
        block_queue = self._queue
        if block_queue is None:
            return
        while True:
            block = block_queue.get()
            if block is None:
                return
            self._bus.publish(
                AudioBlockCaptured(
                    samples=block,
                    sample_rate_hz=self._sample_rate_hz,
                    timestamp=self._clock.now(),
                ),
            )

    def _stop_worker(self) -> None:
        block_queue = self._queue
        worker = self._thread
        if block_queue is not None and worker is not None:
            while True:
                try:
                    block_queue.get_nowait()
                except queue.Empty:
                    break
            block_queue.put(None)
        if worker is not None and worker is not threading.current_thread():
            worker.join(WORKER_JOIN_TIMEOUT_S)
            if worker.is_alive():
                logger.warning(
                    "Audio capture worker did not stop within %.0fs",
                    WORKER_JOIN_TIMEOUT_S,
                )
        self._thread = None

    def stop(self) -> None:
        """Stop the stream, discard queued blocks, and join the worker. Idempotent."""
        if self._stream is None and self._thread is None:
            return
        self._stopping = True
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception as exc:
                logger.debug("Error stopping input stream: %s", exc)
            try:
                stream.close()
            except Exception as exc:
                logger.debug("Error closing input stream: %s", exc)

        self._stop_worker()
        if self._dropped_blocks:
            logger.warning(
                "Dropped %d audio block(s) because processing could not keep up",
                self._dropped_blocks,
            )
        if self._status_flags:
            logger.debug(
                "PortAudio reported callback status flags on %d block(s)",
                self._status_flags,
            )
        self._queue = None
        logger.info("Audio capture stopped")
        self._bus.publish(CaptureStopped(timestamp=self._clock.now()))
