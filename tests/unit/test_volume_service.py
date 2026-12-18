import math

import pytest

from dog_trainer.volume.errors import AppNotFoundError, VolumeBackendError
from dog_trainer.volume.fake import FakeVolumeBackend
from dog_trainer.volume.models import AppAudio, VolumeState, clamp_percent
from dog_trainer.volume.service import VolumeService, normalize_app_name


def app(
    app_id: str,
    name: str,
    binary: str | None,
    percent: float,
    *,
    pid: int | None = None,
    muted: bool = False,
) -> AppAudio:
    return AppAudio(
        id=app_id,
        name=name,
        binary=binary,
        pid=pid,
        volume=VolumeState(percent=percent, muted=muted),
    )


def make_service(
    *,
    default_volume: float = 50.0,
    muted: bool = False,
    apps: list[AppAudio] | None = None,
) -> tuple[FakeVolumeBackend, VolumeService]:
    backend = FakeVolumeBackend(default_volume=default_volume, muted=muted, apps=apps or [])
    return backend, VolumeService(backend)


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("Spotify", "spotify"),
        ("  SPOTIFY  ", "spotify"),
        ("Spotify.exe", "spotify"),
        ("C:\\Program Files\\Spotify\\Spotify.EXE", "spotify"),
        ("/usr/bin/firefox", "firefox"),
        ("My App", "my app"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_app_name(raw: str, normalized: str) -> None:
    assert normalize_app_name(raw) == normalized


def test_set_and_get_default_volume_and_mute() -> None:
    backend, service = make_service(default_volume=40.0)

    assert service.backend_name == "fake"
    assert service.get_default_volume() == VolumeState(percent=40.0, muted=False)

    service.set_default_volume(72.5)
    assert backend.get_default_volume() == VolumeState(percent=72.5, muted=False)

    service.set_default_muted(True)
    assert backend.get_default_volume() == VolumeState(percent=72.5, muted=True)

    service.set_default_muted(False)
    assert backend.get_default_volume() == VolumeState(percent=72.5, muted=False)


@pytest.mark.parametrize(
    ("requested", "expected"),
    [(-20.0, 0.0), (0.0, 0.0), (33.3, 33.3), (100.0, 100.0), (150.0, 100.0)],
)
def test_set_default_volume_clamps(requested: float, expected: float) -> None:
    backend, service = make_service()

    service.set_default_volume(requested)

    assert backend.get_default_volume().percent == expected


def test_change_default_volume_uses_current_value_and_clamps() -> None:
    backend, service = make_service(default_volume=70.0)

    service.change_default_volume(-15.0)
    assert backend.get_default_volume().percent == 55.0

    service.change_default_volume(-100.0)
    assert backend.get_default_volume().percent == 0.0

    backend.set_default_volume(90.0)
    service.change_default_volume(25.0)
    assert backend.get_default_volume().percent == 100.0


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_volume_values_are_rejected(bad: float) -> None:
    backend, service = make_service(default_volume=60.0)

    with pytest.raises(ValueError, match="finite"):
        service.set_default_volume(bad)
    with pytest.raises(ValueError, match="finite"):
        service.change_default_volume(bad)
    with pytest.raises(ValueError, match="finite"):
        clamp_percent(bad)

    assert backend.get_default_volume().percent == 60.0


def test_volume_state_rejects_out_of_range_values() -> None:
    with pytest.raises(ValueError):
        VolumeState(percent=100.1)
    with pytest.raises(ValueError):
        VolumeState(percent=-0.1)
    with pytest.raises(ValueError):
        VolumeState(percent=math.nan)


def test_list_apps_returns_all_and_filters_by_name_or_binary() -> None:
    apps = [
        app("1", "Spotify", "spotify", 80.0),
        app("2", "Firefox", "firefox", 45.0),
        app("3", "Web Player", "Spotify.exe", 60.0),
    ]
    backend, service = make_service(apps=apps)

    assert service.list_apps() == apps
    assert [item.id for item in service.list_apps("spo")] == []  # exact match, not substring
    assert [item.id for item in service.list_apps("SPOTIFY")] == ["1", "3"]
    assert [item.id for item in service.list_apps("C:\\Apps\\Spotify.exe")] == ["1", "3"]
    assert [item.id for item in service.list_apps("firefox.exe")] == ["2"]

    returned = service.list_apps()
    returned.clear()
    assert len(backend.list_apps()) == 3


def test_unknown_app_filter_returns_empty_list_not_error() -> None:
    _, service = make_service(apps=[app("1", "Spotify", "spotify", 80.0)])

    assert service.list_apps("Missing") == []


def test_set_app_volume_updates_every_matching_stream() -> None:
    backend, service = make_service(
        apps=[
            app("1", "Spotify", "spotify", 80.0),
            app("2", "Spotify", "spotify", 25.0),
            app("3", "Firefox", "firefox", 45.0),
        ],
    )

    service.set_app_volume("SPOTIFY", 130.0)

    by_id = {item.id: item for item in backend.list_apps()}
    assert by_id["1"].volume.percent == 100.0
    assert by_id["2"].volume.percent == 100.0
    assert by_id["3"].volume.percent == 45.0


def test_change_app_volume_uses_each_streams_own_current_volume() -> None:
    backend, service = make_service(
        apps=[
            app("1", "Spotify", "spotify", 80.0),
            app("2", "Spotify", "spotify", 10.0),
            app("3", "Firefox", "firefox", 45.0),
        ],
    )

    service.change_app_volume("spotify.exe", -15.0)

    by_id = {item.id: item for item in backend.list_apps()}
    assert by_id["1"].volume.percent == 65.0
    assert by_id["2"].volume.percent == 0.0
    assert by_id["3"].volume.percent == 45.0

    service.change_app_volume("Spotify", 150.0)
    by_id = {item.id: item for item in backend.list_apps()}
    assert by_id["1"].volume.percent == 100.0
    assert by_id["2"].volume.percent == 100.0


def test_set_app_muted_updates_every_matching_stream() -> None:
    backend, service = make_service(
        apps=[
            app("1", "Spotify", "spotify", 80.0),
            app("2", "Spotify", "spotify", 25.0, muted=True),
            app("3", "Firefox", "firefox", 45.0),
        ],
    )

    service.set_app_muted("spotify", True)
    by_id = {item.id: item for item in backend.list_apps()}
    assert by_id["1"].volume.muted is True
    assert by_id["2"].volume.muted is True
    assert by_id["3"].volume.muted is False
    assert by_id["1"].volume.percent == 80.0

    service.set_app_muted("Spotify.exe", False)
    by_id = {item.id: item for item in backend.list_apps()}
    assert by_id["1"].volume.muted is False
    assert by_id["2"].volume.muted is False


@pytest.mark.parametrize("method", ["set", "change", "mute"])
def test_missing_app_raises_app_not_found(method: str) -> None:
    _, service = make_service(apps=[app("1", "Spotify", "spotify", 80.0)])

    with pytest.raises(AppNotFoundError, match="Missing"):
        if method == "set":
            service.set_app_volume("Missing", 10.0)
        elif method == "change":
            service.change_app_volume("Missing", -10.0)
        else:
            service.set_app_muted("Missing", True)


@pytest.mark.parametrize("query", ["", "   ", "C:\\", ".exe"])
def test_empty_app_selector_is_rejected(query: str) -> None:
    _, service = make_service(apps=[app("1", "Spotify", "spotify", 80.0)])

    with pytest.raises(ValueError, match="must not be empty"):
        service.set_app_volume(query, 10.0)
    with pytest.raises(ValueError, match="must not be empty"):
        service.list_apps(query)


def test_backend_error_propagates_unchanged() -> None:
    class DisappearingBackend(FakeVolumeBackend):
        def list_apps(self) -> list[AppAudio]:
            # Simulate a stream that disappears between resolution and update.
            return [app("gone", "Spotify", "spotify", 80.0)]

    failing_service = VolumeService(DisappearingBackend())

    with pytest.raises(VolumeBackendError, match="Unknown app audio stream"):
        failing_service.set_app_volume("Spotify", 10.0)
