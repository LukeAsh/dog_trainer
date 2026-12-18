"""Linux volume backend using the ``pactl`` command-line client.

Works with PulseAudio and with PipeWire's PulseAudio-compatible server.
"""

from __future__ import annotations

import json
import logging
import shutil
from typing import Any

from dog_trainer.volume.errors import (
    VolumeBackendError,
    VolumeBackendUnavailableError,
    VolumeCommandError,
    VolumeParseError,
)
from dog_trainer.volume.models import AppAudio, VolumeState, clamp_percent
from dog_trainer.volume.runner import CommandResult, CommandRunner, SubprocessRunner

logger = logging.getLogger(__name__)

DEFAULT_SINK_TOKEN = "@DEFAULT_SINK@"


def _format_percent(percent: float) -> str:
    target = clamp_percent(percent)
    text = f"{target:.3f}".rstrip("0").rstrip(".")
    return f"{text or '0'}%"


def _run_error_detail(result: CommandResult) -> str:
    return result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"


def _parse_percent(value: Any, context: str) -> float:
    if not isinstance(value, str) or not value.strip().endswith("%"):
        raise VolumeParseError(
            f"{context}: expected a percentage string such as '50%', got {value!r}",
        )
    try:
        percent = float(value.strip()[:-1])
    except ValueError as exc:
        raise VolumeParseError(f"{context}: invalid percentage {value!r}") from exc
    if percent < 0.0:
        raise VolumeParseError(f"{context}: negative percentage {value!r}")
    return percent


def _parse_volume_state(payload: dict[str, Any], context: str) -> VolumeState:
    raw_volume = payload.get("volume")
    if not isinstance(raw_volume, dict) or not raw_volume:
        raise VolumeParseError(f"{context}: missing or empty 'volume' object")

    percentages: list[float] = []
    for channel, channel_data in raw_volume.items():
        if not isinstance(channel_data, dict):
            raise VolumeParseError(f"{context}: channel {channel!r} is not an object")
        percentages.append(
            _parse_percent(channel_data.get("value_percent"), f"{context} channel {channel!r}"),
        )

    muted = payload.get("mute", False)
    if not isinstance(muted, bool):
        raise VolumeParseError(f"{context}: 'mute' must be a boolean, got {muted!r}")

    try:
        average = clamp_percent(sum(percentages) / len(percentages))
    except ValueError as exc:
        raise VolumeParseError(f"{context}: invalid volume percentage: {exc}") from exc
    return VolumeState(percent=average, muted=muted)


def _select_sink_state(sinks_payload: Any, sink_name: str) -> VolumeState:
    if not isinstance(sinks_payload, list):
        raise VolumeParseError("pactl list sinks: expected a JSON array")
    for sink in sinks_payload:
        if not isinstance(sink, dict):
            raise VolumeParseError("pactl list sinks: each sink must be a JSON object")
        if sink.get("name") == sink_name:
            return _parse_volume_state(sink, f"sink {sink_name!r}")
    raise VolumeBackendError(f"Default output sink {sink_name!r} was not found in the sink list")


def _optional_pid(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        pid = int(value.strip())
    except ValueError:
        return None
    return pid if pid > 0 else None


def _parse_sink_input(payload: Any) -> AppAudio:
    if not isinstance(payload, dict):
        raise VolumeParseError("pactl list sink-inputs: each entry must be a JSON object")

    raw_index = payload.get("index")
    if not isinstance(raw_index, int) or isinstance(raw_index, bool):
        raise VolumeParseError(f"sink input: expected integer 'index', got {raw_index!r}")
    context = f"sink input {raw_index}"

    raw_properties = payload.get("properties", {})
    if not isinstance(raw_properties, dict):
        raise VolumeParseError(f"{context}: 'properties' must be an object")
    properties = {
        str(key): str(value)
        for key, value in raw_properties.items()
        if value is not None
    }

    app_name = properties.get("application.name", "").strip()
    binary = properties.get("application.process.binary", "").strip() or None
    media_name = properties.get("media.name", "").strip()
    display_name = app_name or binary or media_name or f"Stream {raw_index}"

    return AppAudio(
        id=str(raw_index),
        name=display_name,
        binary=binary,
        pid=_optional_pid(properties.get("application.process.id")),
        volume=_parse_volume_state(payload, context),
    )


def _parse_sink_inputs(payload: Any) -> list[AppAudio]:
    if payload is None:
        return []
    if not isinstance(payload, list):
        raise VolumeParseError("pactl list sink-inputs: expected a JSON array")
    return [_parse_sink_input(item) for item in payload]


def _validate_stream_id(app_id: str) -> str:
    if not app_id.isdecimal():
        raise VolumeBackendError(f"Unknown app audio stream: {app_id!r}")
    return app_id


class PactlBackend:
    """Control the default sink and app sink inputs through ``pactl``."""

    def __init__(
        self,
        *,
        runner: CommandRunner | None = None,
        executable: str = "pactl",
        timeout_s: float = 5.0,
    ) -> None:
        if runner is None:
            if shutil.which(executable) is None:
                raise VolumeBackendUnavailableError(
                    f"{executable!r} was not found on PATH. Install pulseaudio-utils (or the "
                    "package that provides pactl) and make sure a PulseAudio or PipeWire "
                    "Pulse server is running.",
                )
            runner = SubprocessRunner()
        self._runner = runner
        self._executable = executable
        self._timeout_s = timeout_s

    @property
    def name(self) -> str:
        return "pactl"

    def _run(self, *args: str) -> CommandResult:
        command = (self._executable, *args)
        result = self._runner.run(command, timeout=self._timeout_s)
        if result.returncode != 0:
            raise VolumeCommandError(
                f"{' '.join(command)} failed: {_run_error_detail(result)}",
            )
        return result

    def _run_json(self, *args: str) -> Any:
        result = self._run(*args)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise VolumeParseError(
                f"Could not parse JSON from {' '.join(('pactl', *args))}: {exc}",
            ) from exc

    def _default_sink_name(self) -> str:
        result = self._run("get-default-sink")
        sink_name = result.stdout.strip()
        if not sink_name:
            raise VolumeBackendError("pactl reported no default output sink")
        return sink_name

    def get_default_volume(self) -> VolumeState:
        sink_name = self._default_sink_name()
        sinks_payload = self._run_json("-f", "json", "list", "sinks")
        return _select_sink_state(sinks_payload, sink_name)

    def set_default_volume(self, percent: float) -> None:
        self._run("set-sink-volume", DEFAULT_SINK_TOKEN, _format_percent(percent))

    def set_default_muted(self, muted: bool) -> None:
        self._run("set-sink-mute", DEFAULT_SINK_TOKEN, "1" if muted else "0")

    def list_apps(self) -> list[AppAudio]:
        payload = self._run_json("-f", "json", "list", "sink-inputs")
        return _parse_sink_inputs(payload)

    def set_app_volume(self, app_id: str, percent: float) -> None:
        stream_id = _validate_stream_id(app_id)
        self._run("set-sink-input-volume", stream_id, _format_percent(percent))

    def set_app_muted(self, app_id: str, muted: bool) -> None:
        stream_id = _validate_stream_id(app_id)
        self._run("set-sink-input-mute", stream_id, "1" if muted else "0")
