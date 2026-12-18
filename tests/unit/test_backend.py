import sys

import pytest

from dog_trainer.volume.backend import BACKEND_CHOICES, create_backend
from dog_trainer.volume.errors import VolumeBackendUnavailableError
from dog_trainer.volume.fake import FakeVolumeBackend
from dog_trainer.volume.pactl import PactlBackend
from dog_trainer.volume.windows import WindowsVolumeBackend
from tests.helpers import FakeRunner


def test_backend_choices_include_auto_and_explicit_backends() -> None:
    assert BACKEND_CHOICES == ("auto", "pactl", "windows", "fake")


def test_explicit_fake_returns_demo_backend() -> None:
    backend = create_backend("fake")

    assert isinstance(backend, FakeVolumeBackend)
    assert backend.name == "fake"
    assert backend.get_default_volume().percent == 65.0
    assert [app.name for app in backend.list_apps()] == ["Spotify", "Firefox"]
    assert backend.list_apps()[0].volume.percent == 80.0
    assert backend.list_apps()[1].volume.percent == 50.0


def test_fake_backend_constructor_and_demo_are_independent() -> None:
    first = FakeVolumeBackend.demo()
    second = FakeVolumeBackend.demo()
    first.set_default_volume(10.0)
    first.set_app_volume("demo-spotify", 20.0)

    assert second.get_default_volume().percent == 65.0
    assert second.list_apps()[0].volume.percent == 80.0


def test_auto_on_linux_selects_pactl_without_silent_fallback(monkeypatch) -> None:
    if sys.platform != "linux":
        pytest.skip("Linux-specific auto selection")
    monkeypatch.setattr("dog_trainer.volume.pactl.shutil.which", lambda _name: None)

    with pytest.raises(VolumeBackendUnavailableError, match="pactl"):
        create_backend("auto")
    with pytest.raises(VolumeBackendUnavailableError, match="pactl"):
        create_backend("pactl")


def test_pactl_uses_injected_runner(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.backend._is_windows", lambda: False)
    monkeypatch.setattr("dog_trainer.volume.backend._is_linux", lambda: True)

    backend = create_backend("pactl", runner=FakeRunner())

    assert isinstance(backend, PactlBackend)
    assert backend.name == "pactl"


def test_windows_backend_rejected_off_windows(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.backend._is_windows", lambda: False)

    with pytest.raises(VolumeBackendUnavailableError, match="only be used on Windows"):
        create_backend("windows")


def test_auto_on_windows_selects_windows_backend(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.backend._is_windows", lambda: True)
    monkeypatch.setattr("dog_trainer.volume.windows._is_windows", lambda: True)

    backend = create_backend("auto")

    assert isinstance(backend, WindowsVolumeBackend)
    assert backend.name == "windows"


def test_pactl_rejected_on_windows(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.backend._is_windows", lambda: True)

    with pytest.raises(VolumeBackendUnavailableError, match="not available on Windows"):
        create_backend("pactl")


def test_unsupported_platform_auto_raises(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.backend._is_windows", lambda: False)
    monkeypatch.setattr("dog_trainer.volume.backend._is_linux", lambda: False)

    with pytest.raises(VolumeBackendUnavailableError, match="Unsupported platform"):
        create_backend("auto")


def test_pactl_rejected_on_other_platforms(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.backend._is_windows", lambda: False)
    monkeypatch.setattr("dog_trainer.volume.backend._is_linux", lambda: False)

    with pytest.raises(VolumeBackendUnavailableError, match="only supported on Linux"):
        create_backend("pactl")


def test_unknown_backend_name_raises() -> None:
    with pytest.raises(VolumeBackendUnavailableError, match="Unknown volume backend"):
        create_backend("unknown")  # type: ignore[arg-type]
