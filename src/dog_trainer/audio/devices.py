"""Input device discovery and resolution through sounddevice/PortAudio.

``sounddevice`` is imported lazily so the rest of the package (configuration,
volume helpers, event bus, tests) works even when PortAudio is not installed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from dog_trainer.audio.errors import AudioCaptureError

_PORTAUDIO_HINT = (
    "The sounddevice PortAudio library could not be loaded ({error}). "
    "On Debian/Ubuntu install it with 'sudo apt install libportaudio2'; "
    "on Windows the sounddevice wheel bundles PortAudio."
)


@dataclass(frozen=True, slots=True)
class InputDevice:
    """One input-capable device reported by PortAudio."""

    index: int
    name: str
    max_input_channels: int
    default_sample_rate_hz: int
    host_api: str
    is_default: bool


@dataclass(frozen=True, slots=True)
class ResolvedInputDevice:
    """Concrete input device details used to open a stream."""

    index: int | None
    name: str
    max_input_channels: int
    default_sample_rate_hz: float
    host_api: str


def load_sounddevice() -> Any:
    """Import and return ``sounddevice`` or raise a helpful error."""
    try:
        import sounddevice as sd
    except (ImportError, OSError) as exc:
        raise AudioCaptureError(_PORTAUDIO_HINT.format(error=exc)) from exc
    return sd


def _host_api_name(info: dict[str, Any], host_apis: list[Any]) -> str:
    host_api_index = info.get("hostapi")
    if isinstance(host_api_index, int) and 0 <= host_api_index < len(host_apis):
        host_api_info = host_apis[host_api_index]
        if isinstance(host_api_info, dict):
            return str(host_api_info.get("name", "unknown"))
    return "unknown"


def _default_input_index(sd_module: Any) -> int | None:
    try:
        default_pair = sd_module.default.device
        raw_index = default_pair[0]
    except (AttributeError, IndexError, TypeError):
        return None
    if isinstance(raw_index, int) and not isinstance(raw_index, bool) and raw_index >= 0:
        return raw_index
    return None


def list_input_devices(*, sd_module: Any | None = None) -> list[InputDevice]:
    """Return all input-capable devices, marking PortAudio's default input."""
    sd = sd_module or load_sounddevice()
    try:
        raw_devices = list(sd.query_devices())
        host_apis = list(sd.query_hostapis())
    except Exception as exc:
        raise AudioCaptureError(f"Could not query audio devices: {exc}") from exc

    default_index = _default_input_index(sd)
    devices: list[InputDevice] = []
    for position, info in enumerate(raw_devices):
        if not isinstance(info, dict):
            continue
        max_channels = int(info.get("max_input_channels", 0))
        if max_channels <= 0:
            continue
        raw_index = info.get("index", position)
        index = int(raw_index) if isinstance(raw_index, int) else position
        raw_rate = info.get("default_samplerate", 0.0)
        try:
            rate = round(float(raw_rate))
        except (TypeError, ValueError):
            rate = 0
        devices.append(
            InputDevice(
                index=index,
                name=str(info.get("name", f"Device {index}")),
                max_input_channels=max_channels,
                default_sample_rate_hz=rate,
                host_api=_host_api_name(info, host_apis),
                is_default=index == default_index,
            ),
        )
    return devices


def resolve_input_device(
    selector: str | int | None = None,
    *,
    sd_module: Any | None = None,
) -> ResolvedInputDevice:
    """Resolve a device selector to input device details.

    ``None`` selects the operating system's default input device. An integer
    selects a PortAudio device index; a string is matched by PortAudio as a
    device name substring. Raises :class:`AudioCaptureError` with a readable
    message when the device cannot be used for input.
    """
    sd = sd_module or load_sounddevice()
    try:
        if selector is None:
            info = sd.query_devices(kind="input")
        else:
            info = sd.query_devices(selector, "input")
    except Exception as exc:
        selected = "the default input device" if selector is None else repr(selector)
        raise AudioCaptureError(f"Cannot use {selected}: {exc}") from exc

    if not isinstance(info, dict):
        raise AudioCaptureError(f"Unexpected audio device description for {selector!r}")

    name = str(info.get("name", "Unknown input device"))
    max_channels = int(info.get("max_input_channels", 0))
    if max_channels <= 0:
        raise AudioCaptureError(f"Audio device {name!r} has no input channels")

    try:
        sample_rate = float(info.get("default_samplerate", 0.0))
    except (TypeError, ValueError):
        sample_rate = 0.0
    if not math.isfinite(sample_rate) or sample_rate <= 0.0:
        raise AudioCaptureError(f"Audio device {name!r} reported no usable sample rate")

    raw_index = info.get("index")
    index = raw_index if isinstance(raw_index, int) and not isinstance(raw_index, bool) else None
    host_apis = list(sd.query_hostapis()) if hasattr(sd, "query_hostapis") else []
    return ResolvedInputDevice(
        index=index,
        name=name,
        max_input_channels=max_channels,
        default_sample_rate_hz=sample_rate,
        host_api=_host_api_name(info, host_apis),
    )
