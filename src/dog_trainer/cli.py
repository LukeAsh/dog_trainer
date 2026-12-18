"""Command-line interface for dog-trainer."""

from __future__ import annotations

import argparse
import logging
import platform
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from dog_trainer import __version__
from dog_trainer.audio.devices import list_input_devices
from dog_trainer.audio.errors import AudioCaptureError
from dog_trainer.audio.level import LevelMeter
from dog_trainer.audio.source import SoundDeviceSource
from dog_trainer.bus import EventBus
from dog_trainer.clock import Clock, MonotonicClock
from dog_trainer.config import ConfigError, load_config
from dog_trainer.events import SoundLevelSampled
from dog_trainer.runtime import compose_runtime
from dog_trainer.volume.backend import BACKEND_CHOICES, BackendChoice, create_backend
from dog_trainer.volume.errors import AppNotFoundError, VolumeError
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.service import VolumeService

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path("dog-trainer.toml")
DEFAULT_BLOCK_MS = 50
MIN_BLOCK_MS = 10
MAX_BLOCK_MS = 1000


def _format_percent(percent: float) -> str:
    rounded = round(percent, 1)
    if rounded == int(rounded):
        return f"{int(rounded)}%"
    return f"{rounded:.1f}%"


def _format_volume(state: VolumeState) -> str:
    status = "muted" if state.muted else "unmuted"
    return f"{_format_percent(state.percent)} ({status})"


def _format_app(app: AppAudio) -> str:
    details = [f"id={app.id}"]
    if app.binary:
        details.append(f"binary={app.binary}")
    if app.pid is not None:
        details.append(f"pid={app.pid}")
    return f"{app.name}: {_format_volume(app.volume)} [{', '.join(details)}]"


def _parse_device_argument(value: str) -> str | int | None:
    stripped = value.strip()
    if not stripped:
        raise ValueError("--device must not be empty")
    if stripped.casefold() == "default":
        return None
    if stripped.isdecimal():
        return int(stripped)
    return stripped


def _backend_name(value: str) -> BackendChoice:
    return cast(BackendChoice, value)


def _add_config_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-c",
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help=f"path to the TOML config file (default: {DEFAULT_CONFIG_PATH})",
    )


def _add_backend_option(parser: argparse.ArgumentParser, *, default: str | None) -> None:
    help_text = (
        "volume backend; 'auto' picks pactl on Linux and the Windows backend on Windows"
        if default is not None
        else "override the configured volume backend"
    )
    parser.add_argument("--backend", choices=BACKEND_CHOICES, default=default, help=help_text)


def _add_verbose_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS,
        help="enable debug logging",
    )


def _cmd_run(args: argparse.Namespace) -> int:
    config = load_config(Path(args.config))
    backend_choice = _backend_name(args.backend) if args.backend is not None else None
    if args.device is None:
        runtime = compose_runtime(config, backend_choice=backend_choice)
    else:
        runtime = compose_runtime(
            config,
            backend_choice=backend_choice,
            device=_parse_device_argument(args.device),
        )
    runtime.run_forever()
    return 0


def _cmd_monitor(args: argparse.Namespace) -> int:
    block_ms = int(args.block_ms)
    if not MIN_BLOCK_MS <= block_ms <= MAX_BLOCK_MS:
        raise ValueError(f"--block-ms must be between {MIN_BLOCK_MS} and {MAX_BLOCK_MS}")
    selector = _parse_device_argument(args.device) if args.device is not None else None

    bus = EventBus()
    clock: Clock = MonotonicClock()
    meter = LevelMeter(bus, clock)
    source = SoundDeviceSource(bus, clock, device=selector, block_ms=block_ms)
    printed_any = False

    def show_level(event: SoundLevelSampled) -> None:
        nonlocal printed_any
        printed_any = True
        sys.stdout.write(f"\rSound level: {event.level_dbfs:6.1f} dBFS   ")
        sys.stdout.flush()

    unsubscribe = bus.subscribe(SoundLevelSampled, show_level)
    try:
        source.start()
        while True:
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        unsubscribe()
        source.stop()
        meter.close()
        if printed_any:
            sys.stdout.write("\n")
            sys.stdout.flush()
    return 0


def _cmd_devices(_args: argparse.Namespace) -> int:
    devices = list_input_devices()
    if not devices:
        print("No input devices found.")
        return 0
    for device in devices:
        marker = "*" if device.is_default else " "
        print(
            f"{marker} {device.index:>3}  {device.name}  [{device.host_api}]  "
            f"{device.max_input_channels} in, {device.default_sample_rate_hz} Hz",
        )
    print("\n* = PortAudio default input device")
    return 0


def _cmd_apps(args: argparse.Namespace) -> int:
    service = VolumeService(create_backend(_backend_name(args.backend)))
    apps = service.list_apps(args.query)
    if not apps:
        print("No matching active app audio streams.")
        return 0
    for app in apps:
        print(_format_app(app))
    return 0


def _cmd_volume(args: argparse.Namespace) -> int:
    service = VolumeService(create_backend(_backend_name(args.backend)))
    command = args.volume_command
    app_selector: str | None = args.app

    if command == "get":
        if app_selector is None:
            print(f"Default output: {_format_volume(service.get_default_volume())}")
            return 0
        apps = service.list_apps(app_selector)
        if not apps:
            raise AppNotFoundError(app_selector)
        for app in apps:
            print(_format_app(app))
        return 0

    if command == "set":
        percent = float(args.value)
        if app_selector is None:
            service.set_default_volume(percent)
            print(f"Default output: {_format_volume(service.get_default_volume())}")
            return 0
        service.set_app_volume(app_selector, percent)
        for app in service.list_apps(app_selector):
            print(_format_app(app))
        return 0

    if command == "change":
        delta = float(args.value)
        if app_selector is None:
            service.change_default_volume(delta)
            print(f"Default output: {_format_volume(service.get_default_volume())}")
            return 0
        service.change_app_volume(app_selector, delta)
        for app in service.list_apps(app_selector):
            print(_format_app(app))
        return 0

    raise ValueError(f"Unknown volume command: {command!r}")


def _cmd_doctor(args: argparse.Namespace) -> int:
    healthy = True
    print(f"[ok] Python {platform.python_version()}")
    if sys.version_info[:2] != (3, 12):
        print("[warn] dog-trainer is tested with Python 3.12.x")

    try:
        devices = list_input_devices()
    except AudioCaptureError as exc:
        healthy = False
        print(f"[FAIL] Audio input: {exc}")
    else:
        default_devices = [device for device in devices if device.is_default]
        if default_devices:
            print(
                f"[ok] Audio input: default is {default_devices[0].name!r} "
                f"({len(devices)} input device(s) found)",
            )
        elif devices:
            healthy = False
            print(
                f"[FAIL] Audio input: {len(devices)} device(s) found, but PortAudio reports "
                "no default input; select one with the 'device' setting",
            )
        else:
            healthy = False
            print("[FAIL] Audio input: no input devices found")

    try:
        backend = create_backend(_backend_name(args.backend))
        service = VolumeService(backend)
        state = service.get_default_volume()
        apps = service.list_apps()
        print(
            f"[ok] Volume backend {backend.name!r}: default output is {_format_volume(state)}; "
            f"{len(apps)} active app stream(s)",
        )
    except (VolumeError, ValueError) as exc:
        healthy = False
        print(f"[FAIL] Volume backend {args.backend!r}: {exc}")

    return 0 if healthy else 1


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="dog-trainer",
        description="Trigger volume changes when the microphone sound level crosses a threshold.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="enable debug logging")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="listen for sound and run configured actions")
    _add_config_option(run_parser)
    _add_backend_option(run_parser, default=None)
    run_parser.add_argument(
        "--device",
        default=None,
        help="override the configured input device ('default', index, or name substring)",
    )
    _add_verbose_option(run_parser)
    run_parser.set_defaults(handler=_cmd_run)

    monitor_parser = subparsers.add_parser(
        "monitor",
        help="print live sound levels in dBFS to help choose a threshold",
    )
    monitor_parser.add_argument(
        "--device",
        default=None,
        help="input device ('default', index, or name substring; default: OS default)",
    )
    monitor_parser.add_argument(
        "--block-ms",
        type=int,
        default=DEFAULT_BLOCK_MS,
        help=f"audio block duration in milliseconds (default: {DEFAULT_BLOCK_MS})",
    )
    _add_verbose_option(monitor_parser)
    monitor_parser.set_defaults(handler=_cmd_monitor)

    devices_parser = subparsers.add_parser("devices", help="list input devices and the default")
    _add_verbose_option(devices_parser)
    devices_parser.set_defaults(handler=_cmd_devices)

    apps_parser = subparsers.add_parser("apps", help="list active per-app audio streams")
    apps_parser.add_argument("query", nargs="?", default=None, help="optional app filter")
    _add_backend_option(apps_parser, default="auto")
    _add_verbose_option(apps_parser)
    apps_parser.set_defaults(handler=_cmd_apps)

    volume_parser = subparsers.add_parser(
        "volume",
        help="get or change the default output or a per-app volume",
    )
    volume_subparsers = volume_parser.add_subparsers(dest="volume_command", required=True)

    volume_get = volume_subparsers.add_parser("get", help="show current volume")
    volume_get.add_argument("--app", default=None, help="app name or executable to inspect")
    _add_backend_option(volume_get, default="auto")
    _add_verbose_option(volume_get)
    volume_get.set_defaults(handler=_cmd_volume)

    volume_set = volume_subparsers.add_parser("set", help="set volume to a percentage")
    volume_set.add_argument("value", type=float, metavar="PERCENT", help="target volume, 0-100")
    volume_set.add_argument("--app", default=None, help="app name or executable to change")
    _add_backend_option(volume_set, default="auto")
    _add_verbose_option(volume_set)
    volume_set.set_defaults(handler=_cmd_volume)

    volume_change = volume_subparsers.add_parser(
        "change",
        help="adjust volume by percentage points (for example: change -10)",
    )
    volume_change.add_argument(
        "value",
        type=float,
        metavar="DELTA",
        help="relative change in percentage points, may be negative",
    )
    volume_change.add_argument("--app", default=None, help="app name or executable to change")
    _add_backend_option(volume_change, default="auto")
    _add_verbose_option(volume_change)
    volume_change.set_defaults(handler=_cmd_volume)

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="check audio capture, the volume backend, and prerequisites",
    )
    _add_backend_option(doctor_parser, default="auto")
    _add_verbose_option(doctor_parser)
    doctor_parser.set_defaults(handler=_cmd_doctor)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``dog-trainer`` console script."""
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.INFO,
        format="%(asctime)s %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        return int(args.handler(args))
    except (ConfigError, VolumeError, AudioCaptureError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
