import pytest

from dog_trainer.volume.errors import (
    VolumeBackendError,
    VolumeBackendUnavailableError,
    VolumeCommandError,
    VolumeParseError,
)
from dog_trainer.volume.models import AppAudio, VolumeState
from dog_trainer.volume.pactl import PactlBackend
from tests.helpers import FakeRunner, read_pactl_fixture

DEFAULT_SINK = "alsa_output.pci-0000_00_1f.3.analog-stereo"


def make_backend():
    runner = FakeRunner()
    return PactlBackend(runner=runner), runner


def queue_default_sink(runner: FakeRunner, payload=None) -> None:
    runner.queue_result(stdout=DEFAULT_SINK + "\n")
    runner.queue_json(payload if payload is not None else read_pactl_fixture("sinks.json"))


def test_name_and_constructor_with_injected_runner_skips_path_lookup() -> None:
    backend, _ = make_backend()
    assert backend.name == "pactl"


def test_missing_pactl_executable_raises_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("dog_trainer.volume.pactl.shutil.which", lambda _name: None)

    with pytest.raises(VolumeBackendUnavailableError, match="was not found on PATH"):
        PactlBackend()


def test_get_default_volume_selects_default_sink_and_averages_channels() -> None:
    backend, runner = make_backend()
    queue_default_sink(runner)

    state = backend.get_default_volume()

    assert state == VolumeState(percent=50.0, muted=False)
    assert runner.calls == [
        (["pactl", "get-default-sink"], 5.0),
        (["pactl", "-f", "json", "list", "sinks"], 5.0),
    ]


def test_get_default_volume_uses_mute_flag_of_selected_sink() -> None:
    backend, runner = make_backend()
    payload = read_pactl_fixture("sinks.json")
    runner.queue_result(stdout="alsa_output.usb-Headset_1234-00.analog-stereo\n")
    runner.queue_json(payload)

    assert backend.get_default_volume() == VolumeState(percent=85.0, muted=True)


@pytest.mark.parametrize(
    ("requested", "expected_argument"),
    [
        (35.5, "35.5%"),
        (0.0, "0%"),
        (100.0, "100%"),
        (150.0, "100%"),
        (-10.0, "0%"),
        (33.333333, "33.333%"),
        (12.50, "12.5%"),
    ],
)
def test_set_default_volume_formats_and_clamps_percentage(
    requested: float,
    expected_argument: str,
) -> None:
    backend, runner = make_backend()
    runner.queue_result()

    backend.set_default_volume(requested)

    assert runner.calls == [
        (["pactl", "set-sink-volume", "@DEFAULT_SINK@", expected_argument], 5.0),
    ]


@pytest.mark.parametrize(("muted", "argument"), [(True, "1"), (False, "0")])
def test_set_default_muted(muted: bool, argument: str) -> None:
    backend, runner = make_backend()
    runner.queue_result()

    backend.set_default_muted(muted)

    assert runner.calls == [(["pactl", "set-sink-mute", "@DEFAULT_SINK@", argument], 5.0)]


def test_list_apps_parses_sink_inputs() -> None:
    backend, runner = make_backend()
    runner.queue_json(read_pactl_fixture("sink-inputs.json"))

    apps = backend.list_apps()

    assert apps == [
        AppAudio(
            id="111",
            name="Spotify",
            binary="spotify",
            pid=4242,
            volume=VolumeState(percent=80.0, muted=False),
        ),
        AppAudio(
            id="112",
            name="Firefox",
            binary="firefox",
            pid=5151,
            volume=VolumeState(percent=50.0, muted=True),
        ),
        AppAudio(
            id="113",
            name="vlc",
            binary="vlc",
            pid=6262,
            volume=VolumeState(percent=75.0, muted=False),
        ),
    ]
    assert runner.calls == [(["pactl", "-f", "json", "list", "sink-inputs"], 5.0)]


def test_list_apps_returns_empty_list_for_no_streams() -> None:
    backend, runner = make_backend()
    runner.queue_json([])

    assert backend.list_apps() == []


def test_list_apps_treats_json_null_as_empty() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout="null")

    assert backend.list_apps() == []


def test_list_apps_falls_back_through_name_candidates() -> None:
    payload = [
        {
            "index": 1,
            "volume": {"mono": {"value_percent": "50%"}},
            "mute": False,
            "properties": {"media.name": "Some Media"},
        },
        {
            "index": 2,
            "volume": {"mono": {"value_percent": "50%"}},
            "mute": False,
            "properties": {"application.name": "  ", "application.process.id": "not-a-pid"},
        },
        {
            "index": 3,
            "volume": {"mono": {"value_percent": "50%"}},
            "mute": False,
            "properties": {},
        },
    ]
    backend, runner = make_backend()
    runner.queue_json(payload)

    apps = backend.list_apps()

    assert [app.name for app in apps] == ["Some Media", "Stream 2", "Stream 3"]
    assert apps[0].binary is None
    assert apps[0].pid is None
    assert apps[1].pid is None


def test_set_app_volume_and_mute_use_sink_input_id() -> None:
    backend, runner = make_backend()
    runner.queue_result()
    runner.queue_result()
    runner.queue_result()

    backend.set_app_volume("111", 25.5)
    backend.set_app_muted("111", True)
    backend.set_app_muted("111", False)

    assert runner.calls == [
        (["pactl", "set-sink-input-volume", "111", "25.5%"], 5.0),
        (["pactl", "set-sink-input-mute", "111", "1"], 5.0),
        (["pactl", "set-sink-input-mute", "111", "0"], 5.0),
    ]


@pytest.mark.parametrize("app_id", ["", "abc", "@DEFAULT_SINK@", "-1", "12a"])
def test_set_app_rejects_non_numeric_stream_ids_without_running_pactl(app_id: str) -> None:
    backend, runner = make_backend()

    with pytest.raises(VolumeBackendError, match="Unknown app audio stream"):
        backend.set_app_volume(app_id, 10.0)
    with pytest.raises(VolumeBackendError, match="Unknown app audio stream"):
        backend.set_app_muted(app_id, True)

    assert runner.calls == []


def test_nonzero_returncode_raises_command_error_with_stderr() -> None:
    backend, runner = make_backend()
    runner.queue_result(
        stdout="",
        stderr="Connection failure: Connection refused\n",
        returncode=1,
    )

    with pytest.raises(VolumeCommandError, match="Connection refused"):
        backend.set_default_volume(50.0)


def test_nonzero_returncode_without_stderr_uses_stdout_or_exit_code() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout="No such entity", returncode=5)

    with pytest.raises(VolumeCommandError, match="No such entity"):
        backend.set_default_volume(50.0)

    runner.queue_result(stdout="", stderr="", returncode=7)
    with pytest.raises(VolumeCommandError, match="exit code 7"):
        backend.set_default_volume(50.0)


def test_runner_transport_errors_propagate() -> None:
    backend, runner = make_backend()
    runner.queue_exception(VolumeCommandError("Command timed out after 5s"))

    with pytest.raises(VolumeCommandError, match="timed out"):
        backend.set_default_volume(50.0)


def test_missing_default_sink_name_is_an_error() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout="  \n")

    with pytest.raises(VolumeBackendError, match="no default output sink"):
        backend.get_default_volume()


def test_default_sink_missing_from_sink_list_is_an_error() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout="alsa_output.missing\n")
    runner.queue_json(read_pactl_fixture("sinks.json"))

    with pytest.raises(VolumeBackendError, match="was not found in the sink list"):
        backend.get_default_volume()


def test_invalid_json_is_reported_as_parse_error() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout="{not json")

    with pytest.raises(VolumeParseError, match="Could not parse JSON"):
        backend.list_apps()


@pytest.mark.parametrize(
    "payload",
    [
        {"not": "a list"},
        ["not an object"],
        [{"volume": {"mono": {"value_percent": "50%"}}, "mute": False, "properties": {}}],
        [{"index": "1", "volume": {"mono": {"value_percent": "50%"}}, "mute": False}],
        [
            {
                "index": 1,
                "volume": {"mono": {"value_percent": "50%"}},
                "mute": False,
                "properties": [],
            }
        ],
    ],
)
def test_malformed_sink_input_payloads_raise_parse_error(payload) -> None:
    backend, runner = make_backend()
    runner.queue_json(payload)

    with pytest.raises(VolumeParseError):
        backend.list_apps()


def _sink_with_volume(volume, *, mute=True):
    return [
        {
            "name": DEFAULT_SINK,
            "volume": volume,
            "mute": mute,
        },
    ]


@pytest.mark.parametrize(
    "volume",
    [
        None,
        {},
        {"mono": "50%"},
        {"mono": {"value_percent": "loud"}},
        {"mono": {"value_percent": 50}},
        {"mono": {"value_percent": "-5%"}},
        {"mono": {"value_percent": "nan%"}},
    ],
)
def test_malformed_sink_volume_raises_parse_error(volume) -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout=DEFAULT_SINK + "\n")
    runner.queue_json(_sink_with_volume(volume))

    with pytest.raises(VolumeParseError):
        backend.get_default_volume()


def test_non_boolean_sink_mute_raises_parse_error() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout=DEFAULT_SINK + "\n")
    runner.queue_json(_sink_with_volume({"mono": {"value_percent": "50%"}}, mute="yes"))

    with pytest.raises(VolumeParseError, match="'mute' must be a boolean"):
        backend.get_default_volume()


def test_volume_above_100_is_read_clamped() -> None:
    backend, runner = make_backend()
    runner.queue_result(stdout=DEFAULT_SINK + "\n")
    runner.queue_json(_sink_with_volume({"mono": {"value_percent": "150%"}}, mute=False))

    assert backend.get_default_volume() == VolumeState(percent=100.0, muted=False)
