import builtins
import math

import pytest

from dog_trainer.audio.devices import (
    InputDevice,
    list_input_devices,
    load_sounddevice,
    resolve_input_device,
)
from dog_trainer.audio.errors import AudioCaptureError
from tests.fakes import FakeSoundDeviceModule, device_info


def make_module(**kwargs) -> FakeSoundDeviceModule:
    devices = [
        device_info(0, "Built-in Microphone", inputs=2, hostapi=0),
        device_info(1, "HDMI Output", inputs=0, outputs=2, hostapi=1),
        device_info(2, "USB Microphone", inputs=1, sample_rate=44100.0, hostapi=1),
    ]
    return FakeSoundDeviceModule(
        devices,
        host_apis=[{"name": "ALSA"}, {"name": "PulseAudio"}],
        **kwargs,
    )


def test_list_input_devices_marks_default_and_skips_output_only() -> None:
    module = make_module(default_input=0)

    devices = list_input_devices(sd_module=module)

    assert devices == [
        InputDevice(
            index=0,
            name="Built-in Microphone",
            max_input_channels=2,
            default_sample_rate_hz=48000,
            host_api="ALSA",
            is_default=True,
        ),
        InputDevice(
            index=2,
            name="USB Microphone",
            max_input_channels=1,
            default_sample_rate_hz=44100,
            host_api="PulseAudio",
            is_default=False,
        ),
    ]


def test_list_input_devices_handles_no_default_or_bad_fields() -> None:
    module = FakeSoundDeviceModule(
        [
            device_info(0, "Bad rate", sample_rate=math.nan),
            {"name": "No channels", "index": 1, "max_input_channels": 0},
            {"name": "Missing index", "max_input_channels": 1, "hostapi": 99},
            "not a dict",
        ],
        default_input=-1,
    )

    devices = list_input_devices(sd_module=module)

    assert [device.index for device in devices] == [0, 2]
    assert devices[0].default_sample_rate_hz == 0
    assert devices[0].host_api == "Fake API"
    assert devices[0].is_default is False
    assert devices[1].host_api == "unknown"


def test_list_input_devices_wraps_query_failure() -> None:
    module = make_module()

    def broken():
        raise RuntimeError("PortAudio error")

    module.query_devices = broken  # type: ignore[method-assign]

    with pytest.raises(AudioCaptureError, match="Could not query audio devices"):
        list_input_devices(sd_module=module)


def test_list_input_devices_tolerates_hostapi_query_failure() -> None:
    module = make_module()
    module.query_hostapis = lambda: (_ for _ in ()).throw(RuntimeError("no host APIs"))  # type: ignore[method-assign]

    with pytest.raises(AudioCaptureError, match="Could not query audio devices"):
        list_input_devices(sd_module=module)


def test_list_input_devices_handles_missing_default_attribute() -> None:
    module = make_module()

    class NoDefault:
        def query_devices(self):
            return module.devices

        def query_hostapis(self):
            return module.host_apis

    devices = list_input_devices(sd_module=NoDefault())

    assert len(devices) == 2
    assert all(not device.is_default for device in devices)


def test_resolve_default_input_device() -> None:
    module = make_module(default_input=0)

    resolved = resolve_input_device(None, sd_module=module)

    assert resolved.index == 0
    assert resolved.name == "Built-in Microphone"
    assert resolved.max_input_channels == 2
    assert resolved.default_sample_rate_hz == 48000.0
    assert resolved.host_api == "ALSA"


def test_resolve_by_index_and_by_name_substring() -> None:
    module = make_module(default_input=0)

    by_index = resolve_input_device(2, sd_module=module)
    by_name = resolve_input_device("usb", sd_module=module)

    assert by_index.index == 2
    assert by_name.index == 2
    assert by_name.host_api == "PulseAudio"


def test_resolve_rejects_output_only_device() -> None:
    module = make_module(default_input=1)

    with pytest.raises(AudioCaptureError, match="Cannot use 1"):
        resolve_input_device(1, sd_module=module)
    with pytest.raises(AudioCaptureError, match="Cannot use the default input device"):
        resolve_input_device(None, sd_module=module)


def test_resolve_rejects_device_reporting_zero_input_channels() -> None:
    class OddModule:
        def query_devices(self, *_args, **_kwargs):
            return {
                "index": 0,
                "name": "Odd Device",
                "max_input_channels": 0,
                "default_samplerate": 48000.0,
            }

        def query_hostapis(self):
            return []

    with pytest.raises(AudioCaptureError, match="has no input channels"):
        resolve_input_device(0, sd_module=OddModule())


def test_resolve_reports_unknown_selector() -> None:
    module = make_module()

    with pytest.raises(AudioCaptureError, match="Cannot use 99"):
        resolve_input_device(99, sd_module=module)


def test_resolve_rejects_device_without_usable_sample_rate() -> None:
    module = FakeSoundDeviceModule(
        [device_info(0, "Odd Device", sample_rate=0.0)],
    )

    with pytest.raises(AudioCaptureError, match="no usable sample rate"):
        resolve_input_device(0, sd_module=module)


def test_resolve_reports_non_dict_description() -> None:
    module = make_module()
    module.query_devices = lambda *_args, **_kwargs: "unexpected"  # type: ignore[method-assign]

    with pytest.raises(AudioCaptureError, match="Unexpected audio device description"):
        resolve_input_device(0, sd_module=module)


def test_load_sounddevice_reports_missing_portaudio(monkeypatch) -> None:
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "sounddevice":
            raise OSError("PortAudio library not found")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(AudioCaptureError, match="libportaudio2"):
        load_sounddevice()
