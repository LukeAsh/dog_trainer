import math
import sys
from dataclasses import dataclass, field
from types import ModuleType, SimpleNamespace

import pytest

from dog_trainer.volume.errors import VolumeBackendError, VolumeBackendUnavailableError
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.windows import (
    EndpointSnapshot,
    PycawFacade,
    SessionSnapshot,
    WindowsVolumeBackend,
    _session_display_name,
)
from tests.fakes import FakeWindowsFacade, sample_sessions


def make_backend() -> tuple[FakeWindowsFacade, WindowsVolumeBackend]:
    facade = FakeWindowsFacade(
        endpoint=EndpointSnapshot(percent=42.0, muted=False),
        sessions=sample_sessions(),
    )
    return facade, WindowsVolumeBackend(facade=facade)


def test_name_and_default_endpoint_reading() -> None:
    facade, backend = make_backend()

    assert backend.name == "windows"
    assert backend.get_default_volume() == VolumeState(percent=42.0, muted=False)
    assert facade.calls == [("get_default_endpoint",)]


def test_default_volume_snapshot_is_clamped_and_invalid_is_wrapped() -> None:
    backend = WindowsVolumeBackend(facade=FakeWindowsFacade(endpoint=EndpointSnapshot(130.0, True)))
    assert backend.get_default_volume() == VolumeState(percent=100.0, muted=True)

    backend = WindowsVolumeBackend(facade=FakeWindowsFacade(endpoint=EndpointSnapshot(-5.0, False)))
    assert backend.get_default_volume() == VolumeState(percent=0.0, muted=False)

    backend = WindowsVolumeBackend(
        facade=FakeWindowsFacade(endpoint=EndpointSnapshot(math.nan, False))
    )
    with pytest.raises(VolumeBackendError, match="Default Windows output"):
        backend.get_default_volume()


def test_set_default_volume_clamps_before_calling_facade() -> None:
    facade, backend = make_backend()

    backend.set_default_volume(150.0)
    backend.set_default_volume(-20.0)
    backend.set_default_volume(35.5)

    assert facade.calls == [
        ("set_default_volume", 100.0),
        ("set_default_volume", 0.0),
        ("set_default_volume", 35.5),
    ]
    assert backend.get_default_volume().percent == 35.5


def test_set_default_muted() -> None:
    facade, backend = make_backend()

    backend.set_default_muted(True)
    assert backend.get_default_volume().muted is True
    backend.set_default_muted(False)
    assert backend.get_default_volume().muted is False
    assert facade.calls.count(("set_default_muted", True)) == 1
    assert facade.calls.count(("set_default_muted", False)) == 1


def test_list_apps_maps_session_snapshots() -> None:
    _, backend = make_backend()

    assert backend.list_apps() == [
        AppAudio(
            id="spotify-session",
            name="Spotify",
            binary="Spotify.exe",
            pid=1111,
            volume=VolumeState(percent=80.0, muted=False),
        ),
        AppAudio(
            id="firefox-session",
            name="Firefox",
            binary="firefox.exe",
            pid=2222,
            volume=VolumeState(percent=50.0, muted=True),
        ),
    ]


def test_list_apps_wraps_invalid_snapshot_percentage() -> None:
    facade = FakeWindowsFacade(
        sessions=[SessionSnapshot("bad", "Bad", None, None, math.inf, False)],
    )
    backend = WindowsVolumeBackend(facade=facade)

    with pytest.raises(VolumeBackendError, match="Windows audio session 'Bad'"):
        backend.list_apps()


def test_set_app_volume_and_mute_clamp_and_forward() -> None:
    facade, backend = make_backend()

    backend.set_app_volume("spotify-session", 120.0)
    backend.set_app_volume("spotify-session", -5.0)
    backend.set_app_volume("spotify-session", 33.0)
    backend.set_app_muted("firefox-session", False)

    apps = {app.id: app for app in backend.list_apps()}
    assert apps["spotify-session"].volume == VolumeState(percent=33.0, muted=False)
    assert apps["firefox-session"].volume == VolumeState(percent=50.0, muted=False)
    assert ("set_session_volume", "spotify-session", 100.0) in facade.calls
    assert ("set_session_volume", "spotify-session", 0.0) in facade.calls
    assert ("set_session_volume", "spotify-session", 33.0) in facade.calls
    assert ("set_session_muted", "firefox-session", False) in facade.calls


def test_missing_session_raises_backend_error() -> None:
    _, backend = make_backend()

    with pytest.raises(VolumeBackendError, match="no longer active"):
        backend.set_app_volume("gone", 10.0)
    with pytest.raises(VolumeBackendError, match="no longer active"):
        backend.set_app_muted("gone", True)


def test_constructor_without_facade_requires_windows(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.windows._is_windows", lambda: False)

    with pytest.raises(VolumeBackendUnavailableError, match="only be used on Windows"):
        WindowsVolumeBackend()


def test_constructor_without_facade_constructs_pycaw_facade_on_windows(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.windows._is_windows", lambda: True)

    backend = WindowsVolumeBackend()

    assert backend.name == "windows"


@pytest.mark.parametrize(
    ("display", "binary", "pid", "expected"),
    [
        ("Spotify", "Spotify.exe", 10, "Spotify"),
        ("  My App  ", "myapp.exe", 10, "My App"),
        ("@%SystemRoot%\\System32\\shell32.dll,-123", "Spotify.exe", 10, "Spotify"),
        ("", "C:\\Program Files\\App\\Player.exe", 10, "Player"),
        ("", "firefox.EXE", 10, "firefox"),
        ("@indirect", None, 42, "Process 42"),
        (None, None, 7, "Process 7"),
    ],
)
def test_session_display_name_prefers_real_display_name_then_binary(
    display,
    binary,
    pid,
    expected,
) -> None:
    assert _session_display_name(display, binary, pid) == expected


# --- PycawFacade logic against fake pycaw/comtypes modules -----------------


@dataclass
class FakeEndpointVolume:
    scalar: float = 0.5
    muted: bool = False
    calls: list[tuple[object, ...]] = field(default_factory=list)

    def GetMasterVolumeLevelScalar(self) -> float:
        return self.scalar

    def SetMasterVolumeLevelScalar(self, value: float, context) -> None:
        self.calls.append(("SetMasterVolumeLevelScalar", value, context))
        self.scalar = value

    def GetMute(self) -> bool:
        return self.muted

    def SetMute(self, value: bool, context) -> None:
        self.calls.append(("SetMute", value, context))
        self.muted = value


@dataclass
class FakeSimpleAudioVolume:
    scalar: float = 0.5
    muted: bool = False
    calls: list[tuple[object, ...]] = field(default_factory=list)
    broken: bool = False

    def GetMasterVolume(self) -> float:
        if self.broken:
            raise RuntimeError("volume read failed")
        return self.scalar

    def GetMute(self) -> bool:
        if self.broken:
            raise RuntimeError("mute read failed")
        return self.muted

    def SetMasterVolume(self, value: float, context) -> None:
        if self.broken:
            raise RuntimeError("volume write failed")
        self.calls.append(("SetMasterVolume", value, context))
        self.scalar = value

    def SetMute(self, value: bool, context) -> None:
        if self.broken:
            raise RuntimeError("mute write failed")
        self.calls.append(("SetMute", value, context))
        self.muted = value


@dataclass
class FakeProcess:
    name_value: str
    pid: int

    def name(self) -> str:
        return self.name_value


@dataclass
class FakeAudioSession:
    instance_identifier: str
    identifier: str
    display_name: str
    process: FakeProcess | None
    volume: FakeSimpleAudioVolume
    state: int = 1

    @property
    def State(self) -> int:
        return self.state

    @property
    def Process(self) -> FakeProcess | None:
        return self.process

    @property
    def InstanceIdentifier(self) -> str:
        return self.instance_identifier

    @property
    def Identifier(self) -> str:
        return self.identifier

    @property
    def DisplayName(self) -> str:
        return self.display_name

    @property
    def SimpleAudioVolume(self) -> FakeSimpleAudioVolume:
        return self.volume


@dataclass
class FakeAudioWorld:
    endpoint: FakeEndpointVolume = field(default_factory=FakeEndpointVolume)
    sessions: list[FakeAudioSession] = field(default_factory=list)
    com_inits: int = 0
    fail_speakers: bool = False
    fail_sessions: bool = False

    def get_speakers(self):
        if self.fail_speakers:
            raise RuntimeError("no speakers")
        return SimpleNamespace(EndpointVolume=self.endpoint)

    def get_all_sessions(self):
        if self.fail_sessions:
            raise RuntimeError("session enumeration failed")
        return list(self.sessions)


@pytest.fixture
def fake_world(monkeypatch):
    world = FakeAudioWorld()

    comtypes = ModuleType("comtypes")

    def co_initialize() -> None:
        world.com_inits += 1

    comtypes.CoInitialize = co_initialize  # type: ignore[attr-defined]

    class AudioSessionState:
        Expired = 2

    pycaw_package = ModuleType("pycaw")
    pycaw_package.__path__ = []  # type: ignore[attr-defined]
    pycaw_core = ModuleType("pycaw.pycaw")
    pycaw_core.AudioUtilities = SimpleNamespace(  # type: ignore[attr-defined]
        GetSpeakers=world.get_speakers,
        GetAllSessions=world.get_all_sessions,
    )
    pycaw_constants = ModuleType("pycaw.constants")
    pycaw_constants.AudioSessionState = AudioSessionState  # type: ignore[attr-defined]
    pycaw_package.pycaw = pycaw_core  # type: ignore[attr-defined]
    pycaw_package.constants = pycaw_constants  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "comtypes", comtypes)
    monkeypatch.setitem(sys.modules, "pycaw", pycaw_package)
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", pycaw_core)
    monkeypatch.setitem(sys.modules, "pycaw.constants", pycaw_constants)
    return world


def test_pycaw_endpoint_read_and_update(fake_world) -> None:
    fake_world.endpoint = FakeEndpointVolume(scalar=0.42, muted=False)
    facade = PycawFacade()

    assert facade.get_default_endpoint() == EndpointSnapshot(percent=42.0, muted=False)

    facade.set_default_volume(35.0)
    assert fake_world.endpoint.scalar == pytest.approx(0.35)
    assert fake_world.endpoint.calls[-1] == ("SetMasterVolumeLevelScalar", 0.35, None)

    facade.set_default_muted(True)
    assert fake_world.endpoint.muted is True
    assert fake_world.endpoint.calls[-1] == ("SetMute", True, None)

    assert fake_world.com_inits == 1


def test_pycaw_endpoint_errors_are_wrapped(fake_world) -> None:
    facade = PycawFacade()
    fake_world.fail_speakers = True

    with pytest.raises(VolumeBackendError, match="endpoint access failed"):
        facade.get_default_endpoint()


def test_pycaw_api_without_pycaw_installed_raises_backend_error(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "comtypes", ModuleType("comtypes"))

    # A missing/broken COM runtime is reported as a VolumeBackendError rather
    # than leaking an implementation detail.
    facade = PycawFacade()
    with pytest.raises(VolumeBackendError, match="COM initialization failed"):
        facade.get_default_endpoint()


def test_pycaw_lists_sessions_and_skips_unusable_ones(fake_world) -> None:
    spotify_volume = FakeSimpleAudioVolume(scalar=0.8, muted=False)
    firefox_volume = FakeSimpleAudioVolume(scalar=0.5, muted=True)
    vlc_volume = FakeSimpleAudioVolume(scalar=0.75, muted=False)
    fake_world.sessions = [
        FakeAudioSession(
            instance_identifier="spotify-instance",
            identifier="spotify",
            display_name="Spotify",
            process=FakeProcess("Spotify.exe", 1111),
            volume=spotify_volume,
        ),
        FakeAudioSession(
            instance_identifier="expired-instance",
            identifier="expired",
            display_name="Expired",
            process=FakeProcess("old.exe", 9999),
            volume=FakeSimpleAudioVolume(),
            state=2,
        ),
        FakeAudioSession(
            instance_identifier="system-instance",
            identifier="system",
            display_name="System Sounds",
            process=None,
            volume=FakeSimpleAudioVolume(),
        ),
        FakeAudioSession(
            instance_identifier="broken-instance",
            identifier="broken",
            display_name="Broken",
            process=FakeProcess("broken.exe", 3333),
            volume=FakeSimpleAudioVolume(broken=True),
        ),
        FakeAudioSession(
            instance_identifier="firefox-instance",
            identifier="firefox",
            display_name="",
            process=FakeProcess("firefox.exe", 2222),
            volume=firefox_volume,
        ),
        FakeAudioSession(
            instance_identifier="",
            identifier="",
            display_name="VLC",
            process=FakeProcess("vlc.exe", 4444),
            volume=vlc_volume,
        ),
    ]
    facade = PycawFacade()

    snapshots = facade.list_sessions()

    assert snapshots == [
        SessionSnapshot(
            id="spotify-instance",
            name="Spotify",
            binary="Spotify.exe",
            pid=1111,
            percent=80.0,
            muted=False,
        ),
        SessionSnapshot(
            id="firefox-instance",
            name="firefox",
            binary="firefox.exe",
            pid=2222,
            percent=50.0,
            muted=True,
        ),
        SessionSnapshot(
            id="4444:5",
            name="VLC",
            binary="vlc.exe",
            pid=4444,
            percent=75.0,
            muted=False,
        ),
    ]


def test_pycaw_updates_sessions_and_reports_vanished_session(fake_world) -> None:
    volume = FakeSimpleAudioVolume(scalar=0.8, muted=False)
    fake_world.sessions = [
        FakeAudioSession(
            instance_identifier="spotify-instance",
            identifier="spotify",
            display_name="Spotify",
            process=FakeProcess("Spotify.exe", 1111),
            volume=volume,
        ),
    ]
    facade = PycawFacade()

    facade.set_session_volume("spotify-instance", 25.0)
    facade.set_session_muted("spotify-instance", True)

    assert volume.scalar == pytest.approx(0.25)
    assert volume.calls == [
        ("SetMasterVolume", 0.25, None),
        ("SetMute", True, None),
    ]
    assert volume.muted is True

    with pytest.raises(VolumeBackendError, match="no longer active"):
        facade.set_session_volume("missing", 10.0)
    with pytest.raises(VolumeBackendError, match="no longer active"):
        facade.set_session_muted("missing", True)


def test_pycaw_wraps_session_enumeration_and_update_errors(fake_world) -> None:
    fake_world.fail_sessions = True
    facade = PycawFacade()

    with pytest.raises(VolumeBackendError, match="session enumeration failed"):
        facade.list_sessions()

    fake_world.fail_sessions = False
    broken_volume = FakeSimpleAudioVolume(broken=True)
    fake_world.sessions = [
        FakeAudioSession(
            instance_identifier="broken",
            identifier="broken",
            display_name="Broken",
            process=FakeProcess("broken.exe", 1),
            volume=broken_volume,
        ),
    ]
    with pytest.raises(VolumeBackendError, match="volume update failed"):
        facade.set_session_volume("broken", 10.0)
    with pytest.raises(VolumeBackendError, match="mute update failed"):
        facade.set_session_muted("broken", True)
