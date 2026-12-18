import pytest

from dog_trainer.volume.backend import VolumeBackend
from dog_trainer.volume.errors import VolumeBackendError
from dog_trainer.volume.fake import FakeVolumeBackend
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.windows import EndpointSnapshot, SessionSnapshot, WindowsVolumeBackend
from tests.fakes import FakeWindowsFacade


def make_fake_backend() -> VolumeBackend:
    return FakeVolumeBackend(
        default_volume=50.0,
        apps=[
            AppAudio(
                id="fake-1",
                name="Spotify",
                binary="Spotify.exe",
                pid=1111,
                volume=VolumeState(percent=60.0, muted=False),
            ),
            AppAudio(
                id="fake-2",
                name="Firefox",
                binary="Firefox.exe",
                pid=2222,
                volume=VolumeState(percent=50.0, muted=True),
            ),
        ],
    )


def make_windows_backend() -> VolumeBackend:
    facade = FakeWindowsFacade(
        endpoint=EndpointSnapshot(percent=50.0, muted=False),
        sessions=[
            SessionSnapshot("win-1", "Spotify", "Spotify.exe", 1111, 60.0, False),
            SessionSnapshot("win-2", "Firefox", "Firefox.exe", 2222, 50.0, True),
        ],
    )
    return WindowsVolumeBackend(facade=facade)


@pytest.fixture(params=[make_fake_backend, make_windows_backend], ids=["fake", "windows"])
def backend(request) -> VolumeBackend:
    return request.param()


def app_by_name(backend: VolumeBackend, name: str) -> AppAudio:
    matches = [app for app in backend.list_apps() if app.name == name]
    assert len(matches) == 1
    return matches[0]


def test_default_volume_roundtrip_clamping_and_mute(backend: VolumeBackend) -> None:
    assert backend.get_default_volume() == VolumeState(percent=50.0, muted=False)

    backend.set_default_volume(37.5)
    assert backend.get_default_volume() == VolumeState(percent=37.5, muted=False)

    backend.set_default_volume(150.0)
    assert backend.get_default_volume().percent == 100.0

    backend.set_default_volume(-5.0)
    assert backend.get_default_volume().percent == 0.0

    backend.set_default_volume(64.0)
    backend.set_default_muted(True)
    assert backend.get_default_volume() == VolumeState(percent=64.0, muted=True)

    backend.set_default_muted(False)
    assert backend.get_default_volume() == VolumeState(percent=64.0, muted=False)
    assert backend.name in {"fake", "windows"}


def test_app_volume_roundtrip_clamping_and_mute(backend: VolumeBackend) -> None:
    spotify = app_by_name(backend, "Spotify")
    firefox = app_by_name(backend, "Firefox")
    assert spotify.volume == VolumeState(percent=60.0, muted=False)
    assert firefox.volume == VolumeState(percent=50.0, muted=True)

    backend.set_app_volume(spotify.id, 25.5)
    assert app_by_name(backend, "Spotify").volume == VolumeState(percent=25.5, muted=False)

    backend.set_app_volume(spotify.id, 130.0)
    assert app_by_name(backend, "Spotify").volume.percent == 100.0

    backend.set_app_volume(spotify.id, -1.0)
    assert app_by_name(backend, "Spotify").volume.percent == 0.0

    backend.set_app_muted(spotify.id, True)
    assert app_by_name(backend, "Spotify").volume == VolumeState(percent=0.0, muted=True)

    backend.set_app_muted(spotify.id, False)
    assert app_by_name(backend, "Spotify").volume == VolumeState(percent=0.0, muted=False)

    # Other apps are untouched.
    assert app_by_name(backend, "Firefox").volume == VolumeState(percent=50.0, muted=True)


def test_unknown_app_id_raises_backend_error(backend: VolumeBackend) -> None:
    with pytest.raises(VolumeBackendError):
        backend.set_app_volume("does-not-exist", 10.0)
    with pytest.raises(VolumeBackendError):
        backend.set_app_muted("does-not-exist", True)
