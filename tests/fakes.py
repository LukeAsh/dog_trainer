"""Reusable test doubles for platform-specific adapters."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np

from dog_trainer.volume.errors import VolumeBackendError
from dog_trainer.volume.windows import EndpointSnapshot, SessionSnapshot


def device_info(
    index: int,
    name: str,
    *,
    inputs: int = 1,
    outputs: int = 0,
    sample_rate: float = 48000.0,
    hostapi: int = 0,
) -> dict[str, Any]:
    """Build a sounddevice-style device info dictionary."""
    return {
        "name": name,
        "index": index,
        "hostapi": hostapi,
        "max_input_channels": inputs,
        "max_output_channels": outputs,
        "default_samplerate": sample_rate,
    }


class FakeInputStream:
    """Stand-in for sounddevice.InputStream used by audio source tests."""

    def __init__(self, module: FakeSoundDeviceModule, kwargs: dict[str, Any]) -> None:
        self._module = module
        self.kwargs = kwargs
        self.callback = kwargs["callback"]
        self.finished_callback = kwargs["finished_callback"]
        self.started = False
        self.closed = False

    def start(self) -> None:
        if self._module.fail_start:
            raise RuntimeError("Failed to start stream")
        self.started = True

    def stop(self) -> None:
        self.started = False
        self._module.stopped_streams += 1

    def close(self) -> None:
        self.closed = True
        self._module.closed_streams += 1

    def emit(self, indata: Any, *, status: Any = None) -> None:
        """Invoke the PortAudio callback synchronously."""
        frames = indata if isinstance(indata, np.ndarray) else np.asarray(indata, dtype=np.float32)
        self.callback(frames, len(frames), None, status)

    def finish(self) -> None:
        """Simulate PortAudio calling the finished callback."""
        self.finished_callback()


class FakeSoundDeviceModule:
    """Small sounddevice-like module that does not touch PortAudio."""

    def __init__(
        self,
        devices: Sequence[dict[str, Any]],
        *,
        host_apis: Sequence[dict[str, Any]] | None = None,
        default_input: int = 0,
        fail_open_channels: Sequence[int] = (),
        fail_start: bool = False,
    ) -> None:
        self.devices = [dict(device) if isinstance(device, dict) else device for device in devices]
        self.host_apis = [dict(api) for api in (host_apis or [{"name": "Fake API"}])]
        self.default = SimpleNamespace(device=[default_input, -1])
        self.fail_open_channels = set(fail_open_channels)
        self.fail_start = fail_start
        self.attempts: list[dict[str, Any]] = []
        self.streams: list[FakeInputStream] = []
        self.stopped_streams = 0
        self.closed_streams = 0

    def query_devices(self, device: int | str | None = None, kind: str | None = None) -> Any:
        if device is None and kind is None:
            return [dict(item) if isinstance(item, dict) else item for item in self.devices]
        if device is None:
            default_index = self.default.device[0] if kind == "input" else self.default.device[1]
            matches = [item for item in self.devices if item["index"] == default_index]
            if not matches:
                raise ValueError("No default device")
            info = matches[0]
        elif isinstance(device, int):
            matches = [item for item in self.devices if item["index"] == device]
            if not matches:
                raise ValueError(f"Invalid device index {device}")
            info = matches[0]
        else:
            needle = device.casefold()
            matches = [item for item in self.devices if needle in item["name"].casefold()]
            if not matches:
                raise ValueError(f"No device matching {device!r}")
            info = matches[0]
        if kind == "input" and info.get("max_input_channels", 0) <= 0:
            raise ValueError("Device does not support input")
        return dict(info)

    def query_hostapis(self) -> list[dict[str, Any]]:
        return [dict(api) for api in self.host_apis]

    def InputStream(self, **kwargs: Any) -> FakeInputStream:
        self.attempts.append(dict(kwargs))
        channels = kwargs["channels"]
        if channels in self.fail_open_channels:
            raise RuntimeError(f"Invalid number of channels {channels}")
        stream = FakeInputStream(self, kwargs)
        self.streams.append(stream)
        return stream


class FakeWindowsFacade:
    """In-memory WindowsAudioFacade used to test the Windows backend off-Windows."""

    def __init__(
        self,
        *,
        endpoint: EndpointSnapshot | None = None,
        sessions: Sequence[SessionSnapshot] = (),
    ) -> None:
        self.endpoint = endpoint or EndpointSnapshot(percent=50.0, muted=False)
        self.sessions: dict[str, SessionSnapshot] = {session.id: session for session in sessions}
        self.calls: list[tuple[object, ...]] = []

    def get_default_endpoint(self) -> EndpointSnapshot:
        self.calls.append(("get_default_endpoint",))
        return self.endpoint

    def set_default_volume(self, percent: float) -> None:
        self.calls.append(("set_default_volume", percent))
        self.endpoint = replace(self.endpoint, percent=percent)

    def set_default_muted(self, muted: bool) -> None:
        self.calls.append(("set_default_muted", muted))
        self.endpoint = replace(self.endpoint, muted=muted)

    def list_sessions(self) -> list[SessionSnapshot]:
        self.calls.append(("list_sessions",))
        return list(self.sessions.values())

    def set_session_volume(self, session_id: str, percent: float) -> None:
        self.calls.append(("set_session_volume", session_id, percent))
        if session_id not in self.sessions:
            raise VolumeBackendError(f"App audio session is no longer active: {session_id!r}")
        session = self.sessions[session_id]
        self.sessions[session_id] = replace(session, percent=percent)

    def set_session_muted(self, session_id: str, muted: bool) -> None:
        self.calls.append(("set_session_muted", session_id, muted))
        if session_id not in self.sessions:
            raise VolumeBackendError(f"App audio session is no longer active: {session_id!r}")
        session = self.sessions[session_id]
        self.sessions[session_id] = replace(session, muted=muted)


def sample_sessions() -> list[SessionSnapshot]:
    return [
        SessionSnapshot(
            id="spotify-session",
            name="Spotify",
            binary="Spotify.exe",
            pid=1111,
            percent=80.0,
            muted=False,
        ),
        SessionSnapshot(
            id="firefox-session",
            name="Firefox",
            binary="firefox.exe",
            pid=2222,
            percent=50.0,
            muted=True,
        ),
    ]
