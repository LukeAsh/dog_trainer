"""Windows volume backend using Windows Core Audio through pycaw.

The COM-facing code is isolated in :class:`PycawFacade`. The backend itself
talks only to the small :class:`WindowsAudioFacade` protocol, which keeps its
mapping logic testable without Windows or COM.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from dog_trainer.volume.errors import VolumeBackendError, VolumeBackendUnavailableError
from dog_trainer.volume.models import AppAudio, VolumeState, clamp_percent

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EndpointSnapshot:
    """Plain-data snapshot of the default render endpoint."""

    percent: float
    muted: bool


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """Plain-data snapshot of one Windows audio session."""

    id: str
    name: str
    binary: str | None
    pid: int | None
    percent: float
    muted: bool


class WindowsAudioFacade(Protocol):
    """Narrow interface over the Windows Core Audio operations we need."""

    def get_default_endpoint(self) -> EndpointSnapshot:
        """Read the default render endpoint's volume and mute state."""
        ...

    def set_default_volume(self, percent: float) -> None:
        """Set the default render endpoint's volume percentage."""
        ...

    def set_default_muted(self, muted: bool) -> None:
        """Mute or unmute the default render endpoint."""
        ...

    def list_sessions(self) -> list[SessionSnapshot]:
        """List active application audio sessions on the default endpoint."""
        ...

    def set_session_volume(self, session_id: str, percent: float) -> None:
        """Set the volume of an active session identified by ``session_id``."""
        ...

    def set_session_muted(self, session_id: str, muted: bool) -> None:
        """Mute or unmute an active session identified by ``session_id``."""
        ...


def _state_from_snapshot(percent: float, muted: bool, context: str) -> VolumeState:
    try:
        return VolumeState(percent=clamp_percent(percent), muted=bool(muted))
    except ValueError as exc:
        raise VolumeBackendError(f"{context}: {exc}") from exc


def _is_windows() -> bool:
    # A function call keeps type checkers from pruning the Windows-only branch.
    return sys.platform == "win32"


class WindowsVolumeBackend:
    """Volume backend backed by a :class:`WindowsAudioFacade`."""

    def __init__(self, facade: WindowsAudioFacade | None = None) -> None:
        if facade is None:
            if not _is_windows():
                raise VolumeBackendUnavailableError(
                    "The Windows volume backend can only be used on Windows.",
                )
            facade = PycawFacade()
        self._facade = facade

    @property
    def name(self) -> str:
        return "windows"

    def get_default_volume(self) -> VolumeState:
        snapshot = self._facade.get_default_endpoint()
        return _state_from_snapshot(snapshot.percent, snapshot.muted, "Default Windows output")

    def set_default_volume(self, percent: float) -> None:
        self._facade.set_default_volume(clamp_percent(percent))

    def set_default_muted(self, muted: bool) -> None:
        self._facade.set_default_muted(muted)

    def list_apps(self) -> list[AppAudio]:
        apps: list[AppAudio] = []
        for session in self._facade.list_sessions():
            state = _state_from_snapshot(
                session.percent,
                session.muted,
                f"Windows audio session {session.name!r}",
            )
            apps.append(
                AppAudio(
                    id=session.id,
                    name=session.name,
                    binary=session.binary,
                    pid=session.pid,
                    volume=state,
                ),
            )
        return apps

    def set_app_volume(self, app_id: str, percent: float) -> None:
        self._facade.set_session_volume(app_id, clamp_percent(percent))

    def set_app_muted(self, app_id: str, muted: bool) -> None:
        self._facade.set_session_muted(app_id, muted)


def _session_display_name(display_name: object, binary: str | None, pid: int) -> str:
    """Pick a friendly session name, preferring a real display name."""
    if isinstance(display_name, str):
        cleaned = display_name.strip()
        if cleaned and not cleaned.startswith("@"):
            return cleaned
    if binary:
        stem = binary.replace("\\", "/").rsplit("/", 1)[-1]
        if stem.casefold().endswith(".exe"):
            stem = stem[: -len(".exe")]
        if stem:
            return stem
    return f"Process {pid}"


class PycawFacade:
    """Windows Core Audio facade implemented with pycaw and comtypes.

    pycaw is imported lazily so this module can be imported and its mapping
    logic tested on non-Windows systems. COM is initialized once per calling
    thread; the action dispatcher uses one long-lived worker thread, and every
    COM operation re-enumerates endpoints and sessions instead of caching
    interface pointers.
    """

    def __init__(self) -> None:
        self._thread_state = threading.local()

    @staticmethod
    def _ensure_com_initialized(thread_state: threading.local) -> None:
        if getattr(thread_state, "com_initialized", False):
            return
        try:
            import comtypes

            comtypes.CoInitialize()
        except Exception as exc:
            raise VolumeBackendError(f"Windows COM initialization failed: {exc}") from exc
        thread_state.com_initialized = True

    def _endpoint(self) -> Any:
        self._ensure_com_initialized(self._thread_state)
        try:
            from pycaw.pycaw import AudioUtilities

            device = AudioUtilities.GetSpeakers()
        except Exception as exc:
            raise VolumeBackendError(f"Windows audio endpoint access failed: {exc}") from exc
        if device is None:
            raise VolumeBackendError("No default Windows output device is available")
        try:
            return device.EndpointVolume
        except Exception as exc:
            raise VolumeBackendError(f"Windows audio endpoint access failed: {exc}") from exc

    def _iter_sessions(self) -> Iterator[tuple[str, Any, Any, Any]]:
        """Yield ``(session_id, session, process, simple_audio_volume)`` tuples."""
        self._ensure_com_initialized(self._thread_state)
        try:
            from pycaw.constants import AudioSessionState
            from pycaw.pycaw import AudioUtilities

            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            raise VolumeBackendError(f"Windows audio session enumeration failed: {exc}") from exc

        for position, session in enumerate(sessions):
            try:
                if session.State == AudioSessionState.Expired:
                    continue
                process = session.Process
                if process is None:
                    # System Sounds and other sessions without a process cannot be
                    # selected by an application name.
                    continue
                pid = int(process.pid)
                identifier = str(session.InstanceIdentifier or session.Identifier or "").strip()
                if not identifier:
                    identifier = f"{pid}:{position}"
                simple_volume = session.SimpleAudioVolume
            except Exception as exc:
                logger.debug("Skipping unreadable Windows audio session: %s", exc)
                continue
            yield identifier, session, process, simple_volume

    def get_default_endpoint(self) -> EndpointSnapshot:
        endpoint = self._endpoint()
        try:
            scalar = float(endpoint.GetMasterVolumeLevelScalar())
            muted = bool(endpoint.GetMute())
        except Exception as exc:
            raise VolumeBackendError(f"Windows master volume read failed: {exc}") from exc
        return EndpointSnapshot(percent=scalar * 100.0, muted=muted)

    def set_default_volume(self, percent: float) -> None:
        endpoint = self._endpoint()
        try:
            endpoint.SetMasterVolumeLevelScalar(clamp_percent(percent) / 100.0, None)
        except Exception as exc:
            raise VolumeBackendError(f"Windows master volume update failed: {exc}") from exc

    def set_default_muted(self, muted: bool) -> None:
        endpoint = self._endpoint()
        try:
            endpoint.SetMute(bool(muted), None)
        except Exception as exc:
            raise VolumeBackendError(f"Windows master mute update failed: {exc}") from exc

    def list_sessions(self) -> list[SessionSnapshot]:
        snapshots: list[SessionSnapshot] = []
        for session_id, session, process, simple_volume in self._iter_sessions():
            try:
                percent = float(simple_volume.GetMasterVolume()) * 100.0
                muted = bool(simple_volume.GetMute())
                raw_name = process.name()
                binary = str(raw_name) if raw_name else None
                pid = int(process.pid)
                name = _session_display_name(session.DisplayName, binary, pid)
            except Exception as exc:
                logger.debug("Skipping unreadable Windows audio session: %s", exc)
                continue
            snapshots.append(
                SessionSnapshot(
                    id=session_id,
                    name=name,
                    binary=binary,
                    pid=pid,
                    percent=percent,
                    muted=muted,
                ),
            )
        return snapshots

    def _update_session(
        self,
        session_id: str,
        operation: Callable[[Any], None],
        action_name: str,
    ) -> None:
        for current_id, _session, _process, simple_volume in self._iter_sessions():
            if current_id != session_id:
                continue
            try:
                operation(simple_volume)
            except Exception as exc:
                raise VolumeBackendError(f"Windows app {action_name} update failed: {exc}") from exc
            return
        raise VolumeBackendError(f"App audio session is no longer active: {session_id!r}")

    def set_session_volume(self, session_id: str, percent: float) -> None:
        value = clamp_percent(percent) / 100.0
        self._update_session(
            session_id,
            lambda volume: volume.SetMasterVolume(value, None),
            "volume",
        )

    def set_session_muted(self, session_id: str, muted: bool) -> None:
        self._update_session(
            session_id,
            lambda volume: volume.SetMute(bool(muted), None),
            "mute",
        )
