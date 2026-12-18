import subprocess
from typing import Any

import pytest

from dog_trainer.volume.errors import VolumeBackendUnavailableError, VolumeCommandError
from dog_trainer.volume.runner import CommandResult, SubprocessRunner


def test_runs_command_without_shell_and_captures_output(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, 0, stdout="out\n", stderr="err\n")

    monkeypatch.setattr("dog_trainer.volume.runner.subprocess.run", fake_run)
    runner = SubprocessRunner()

    result = runner.run(["pactl", "get-default-sink"], timeout=2.5)

    assert result == CommandResult(returncode=0, stdout="out\n", stderr="err\n")
    assert captured["command"] == ["pactl", "get-default-sink"]
    kwargs = captured["kwargs"]
    assert kwargs["capture_output"] is True
    assert kwargs["check"] is False
    assert kwargs["shell"] is not True
    assert kwargs["text"] is True
    assert kwargs["timeout"] == 2.5
    assert kwargs["stdin"] is subprocess.DEVNULL


def test_missing_executable_maps_to_unavailable(monkeypatch) -> None:
    def fake_run(*_args, **_kwargs):
        raise FileNotFoundError("pactl")

    monkeypatch.setattr("dog_trainer.volume.runner.subprocess.run", fake_run)

    with pytest.raises(VolumeBackendUnavailableError, match="Executable not found"):
        SubprocessRunner().run(["pactl"], timeout=1.0)


def test_timeout_maps_to_command_error(monkeypatch) -> None:
    def fake_run(command, **_kwargs):
        raise subprocess.TimeoutExpired(command, 1.0)

    monkeypatch.setattr("dog_trainer.volume.runner.subprocess.run", fake_run)

    with pytest.raises(VolumeCommandError, match="timed out after 1s"):
        SubprocessRunner().run(["pactl", "get-default-sink"], timeout=1.0)


def test_other_os_errors_map_to_command_error(monkeypatch) -> None:
    def fake_run(*_args, **_kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr("dog_trainer.volume.runner.subprocess.run", fake_run)

    with pytest.raises(VolumeCommandError, match="permission denied"):
        SubprocessRunner().run(["/usr/bin/pactl"], timeout=1.0)
