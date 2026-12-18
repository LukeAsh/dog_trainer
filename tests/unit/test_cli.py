from typing import ClassVar

import pytest

import dog_trainer.cli as cli
from dog_trainer.audio.devices import InputDevice
from dog_trainer.audio.errors import AudioCaptureError
from dog_trainer.audio.source import CaptureInfo
from dog_trainer.config import ConfigError
from dog_trainer.events import SoundLevelSampled
from dog_trainer.volume.errors import VolumeBackendUnavailableError


def test_version_flag(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--version"])

    assert exc_info.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_no_command_is_usage_error(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main([])

    assert exc_info.value.code == 2
    assert "usage:" in capsys.readouterr().err


def test_help_lists_all_commands(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--help"])

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    for command in ("run", "monitor", "devices", "apps", "volume", "doctor"):
        assert command in output


# --- volume / apps with the fake backend -----------------------------------


def test_volume_get_default_with_fake_backend(capsys) -> None:
    assert cli.main(["volume", "get", "--backend", "fake"]) == 0

    assert capsys.readouterr().out.strip() == "Default output: 65% (unmuted)"


def test_volume_get_app_with_fake_backend(capsys) -> None:
    assert cli.main(["volume", "get", "--backend", "fake", "--app", "spotify.exe"]) == 0

    output = capsys.readouterr().out.strip()
    assert "Spotify: 80% (unmuted)" in output
    assert "binary=spotify" in output
    assert "pid=1001" in output


def test_volume_get_missing_app_returns_2(capsys) -> None:
    assert cli.main(["volume", "get", "--backend", "fake", "--app", "missing"]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "AppNotFoundError" not in captured.err
    assert "error:" in captured.err
    assert "missing" in captured.err


def test_volume_set_default_and_app(capsys) -> None:
    assert cli.main(["volume", "set", "--backend", "fake", "42.5"]) == 0
    assert capsys.readouterr().out.strip() == "Default output: 42.5% (unmuted)"

    # Each invocation creates a fresh demo backend, so app changes are checked
    # through the command's own output.
    assert cli.main(["volume", "set", "--backend", "fake", "--app", "Spotify", "30"]) == 0
    output = capsys.readouterr().out
    assert "Spotify: 30% (unmuted)" in output


def test_volume_change_default_and_app(capsys) -> None:
    assert cli.main(["volume", "change", "--backend", "fake", "-10"]) == 0
    assert capsys.readouterr().out.strip() == "Default output: 55% (unmuted)"

    assert cli.main(["volume", "change", "--backend", "fake", "--app", "spotify", "-15"]) == 0
    assert "Spotify: 65% (unmuted)" in capsys.readouterr().out


def test_volume_rejects_non_numeric_value(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["volume", "set", "--backend", "fake", "loud"])

    assert exc_info.value.code == 2
    assert "invalid float value" in capsys.readouterr().err


def test_apps_lists_all_and_filters(capsys) -> None:
    assert cli.main(["apps", "--backend", "fake"]) == 0
    output = capsys.readouterr().out
    assert "Spotify" in output
    assert "Firefox" in output

    assert cli.main(["apps", "--backend", "fake", "fire"]) == 0
    assert capsys.readouterr().out.strip() == "No matching active app audio streams."

    assert cli.main(["apps", "--backend", "fake", "FIREFOX"]) == 0
    output = capsys.readouterr().out
    assert "Firefox" in output
    assert "Spotify" not in output


def test_backend_errors_are_reported_with_exit_code_2(monkeypatch, capsys) -> None:
    def fail(_choice):
        raise VolumeBackendUnavailableError("no audio server")

    monkeypatch.setattr(cli, "create_backend", fail)

    assert cli.main(["apps", "--backend", "fake"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: no audio server" in captured.err


# --- devices / doctor -------------------------------------------------------


def test_devices_lists_input_devices(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        cli,
        "list_input_devices",
        lambda: [
            InputDevice(0, "Built-in Microphone", 2, 48000, "ALSA", True),
            InputDevice(2, "USB Mic", 1, 44100, "PulseAudio", False),
        ],
    )

    assert cli.main(["devices"]) == 0

    output = capsys.readouterr().out
    assert "*   0  Built-in Microphone  [ALSA]  2 in, 48000 Hz" in output
    assert "    2  USB Mic  [PulseAudio]  1 in, 44100 Hz" in output
    assert "* = PortAudio default input device" in output


def test_devices_empty_and_capture_error(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "list_input_devices", list)
    assert cli.main(["devices"]) == 0
    assert "No input devices found." in capsys.readouterr().out

    def fail():
        raise AudioCaptureError("PortAudio missing")

    monkeypatch.setattr(cli, "list_input_devices", fail)
    assert cli.main(["devices"]) == 2
    assert "error: PortAudio missing" in capsys.readouterr().err


def test_doctor_reports_healthy_environment(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        cli,
        "list_input_devices",
        lambda: [InputDevice(0, "Built-in Microphone", 2, 48000, "ALSA", True)],
    )

    assert cli.main(["doctor", "--backend", "fake"]) == 0

    output = capsys.readouterr().out
    assert "[ok] Python" in output
    assert "[ok] Audio input: default is 'Built-in Microphone'" in output
    assert "[ok] Volume backend 'fake'" in output


def test_doctor_reports_missing_devices_and_bad_backend(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "list_input_devices", list)

    def fail(_choice):
        raise VolumeBackendUnavailableError("no backend")

    monkeypatch.setattr(cli, "create_backend", fail)

    assert cli.main(["doctor"]) == 1
    output = capsys.readouterr().out
    assert "[FAIL] Audio input: no input devices found" in output
    assert "[FAIL] Volume backend" in output
    assert "no backend" in output


def test_doctor_reports_no_default_and_audio_error(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        cli,
        "list_input_devices",
        lambda: [InputDevice(2, "USB Mic", 1, 44100, "ALSA", False)],
    )

    assert cli.main(["doctor", "--backend", "fake"]) == 1
    output = capsys.readouterr().out
    assert "no default input" in output


def test_doctor_reports_portaudio_failure(monkeypatch, capsys) -> None:
    def fail():
        raise AudioCaptureError("PortAudio missing")

    monkeypatch.setattr(cli, "list_input_devices", fail)

    assert cli.main(["doctor", "--backend", "fake"]) == 1
    assert "[FAIL] Audio input: PortAudio missing" in capsys.readouterr().out


# --- run --------------------------------------------------------------------


class RecordingRuntime:
    def __init__(self) -> None:
        self.started = False
        self.ran = False

    def run_forever(self) -> None:
        self.ran = True


def test_run_loads_config_and_composes_runtime(monkeypatch, tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[trigger]
threshold_dbfs = -25.0
cooldown_s = 5.0

[[actions]]
type = "set_default_volume"
percent = 20.0
""",
        encoding="utf-8",
    )
    captured: dict[str, object] = {}
    runtime = RecordingRuntime()

    def fake_compose(config, **kwargs):
        captured["config"] = config
        captured.update(kwargs)
        return runtime

    monkeypatch.setattr(cli, "compose_runtime", fake_compose)

    assert cli.main(["run", "--config", str(config_path), "--backend", "fake"]) == 0
    assert runtime.ran is True
    assert captured["backend_choice"] == "fake"
    assert "device" not in captured  # default path leaves the configured device in place


def test_run_device_override_is_parsed(monkeypatch, tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[trigger]
threshold_dbfs = -25.0
cooldown_s = 5.0

[[actions]]
type = "set_default_volume"
percent = 20.0
""",
        encoding="utf-8",
    )
    captured: dict[str, object] = {}
    runtime = RecordingRuntime()

    def fake_compose(config, **kwargs):
        captured["device"] = kwargs.get("device")
        return runtime

    monkeypatch.setattr(cli, "compose_runtime", fake_compose)

    assert cli.main(["run", "--config", str(config_path), "--device", "3"]) == 0
    assert captured["device"] == 3

    assert cli.main(["run", "--config", str(config_path), "--device", "USB"]) == 0
    assert captured["device"] == "USB"

    assert cli.main(["run", "--config", str(config_path), "--device", "default"]) == 0
    assert captured["device"] is None


def test_run_invalid_config_returns_2(monkeypatch, tmp_path, capsys) -> None:
    config_path = tmp_path / "missing.toml"
    monkeypatch.setattr(
        cli,
        "load_config",
        lambda _path: (_ for _ in ()).throw(ConfigError("bad config")),
    )

    assert cli.main(["run", "--config", str(config_path)]) == 2
    assert "error: bad config" in capsys.readouterr().err


# --- monitor ----------------------------------------------------------------


class FakeMonitorSource:
    instances: ClassVar[list["FakeMonitorSource"]] = []

    def __init__(self, bus, clock, *, device=None, block_ms=50.0) -> None:
        self.bus = bus
        self.device = device
        self.block_ms = block_ms
        self.started = False
        self.stopped = False
        self.captured_info = CaptureInfo(0, "Fake Microphone", 48000, 1, 2400)
        FakeMonitorSource.instances.append(self)

    def start(self) -> CaptureInfo:
        self.started = True
        self.bus.publish(SoundLevelSampled(level_dbfs=-31.25, timestamp=0.0))
        return self.captured_info

    def stop(self) -> None:
        self.stopped = True


def test_monitor_prints_levels_and_stops_cleanly(monkeypatch, capsys) -> None:
    FakeMonitorSource.instances = []
    monkeypatch.setattr(cli, "SoundDeviceSource", FakeMonitorSource)

    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", interrupt)

    assert cli.main(["monitor", "--device", "2", "--block-ms", "25"]) == 0

    output = capsys.readouterr().out
    assert "Sound level:  -31.2 dBFS" in output
    assert output.endswith("\n")
    instance = FakeMonitorSource.instances[0]
    assert instance.device == 2
    assert instance.block_ms == 25
    assert instance.started is True
    assert instance.stopped is True


@pytest.mark.parametrize("block_ms", ["9", "1001", "0"])
def test_monitor_validates_block_ms(block_ms: str, capsys) -> None:
    assert cli.main(["monitor", "--block-ms", block_ms]) == 2
    assert "--block-ms" in capsys.readouterr().err


def test_monitor_rejects_empty_device(capsys) -> None:
    assert cli.main(["monitor", "--device", "  "]) == 2
    assert "--device must not be empty" in capsys.readouterr().err


def test_monitor_reports_capture_error(monkeypatch, capsys) -> None:
    class FailingSource:
        instances: ClassVar[list["FailingSource"]] = []

        def __init__(self, bus, clock, *, device=None, block_ms=50.0) -> None:
            self.stopped = False
            FailingSource.instances.append(self)

        def start(self) -> CaptureInfo:
            raise AudioCaptureError("No microphone")

        def stop(self) -> None:
            self.stopped = True

    FailingSource.instances = []
    monkeypatch.setattr(cli, "SoundDeviceSource", FailingSource)

    assert cli.main(["monitor"]) == 2
    assert "error: No microphone" in capsys.readouterr().err
    assert FailingSource.instances[0].stopped is True


def test_verbose_flag_enables_debug_logging(monkeypatch, capsys) -> None:
    calls: list[int] = []
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kwargs: calls.append(kwargs["level"]))
    monkeypatch.setattr(cli, "list_input_devices", list)

    cli.main(["-v", "devices"])
    assert calls == [cli.logging.DEBUG]
    capsys.readouterr()

    cli.main(["devices"])
    assert calls[-1] == cli.logging.INFO
