from pathlib import Path

import pytest

from dog_trainer.config import (
    AppConfig,
    ChangeDefaultVolumeConfig,
    ConfigError,
    SetAppMutedConfig,
    SetAppVolumeConfig,
    SetDefaultMutedConfig,
    SetDefaultVolumeConfig,
    load_config,
)
from tests.helpers import TESTS_DIR

REPO_ROOT = TESTS_DIR.parent


BASE_CONFIG = """
[trigger]
threshold_dbfs = -25.0
cooldown_s = 5.0

[[actions]]
type = "set_default_volume"
percent = 20.0
"""


def write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_example_config_is_valid() -> None:
    config = load_config(REPO_ROOT / "config.example.toml")

    assert config.audio.device == "default"
    assert config.audio.device_selector is None
    assert config.audio.block_ms == 50
    assert config.volume.backend == "auto"
    assert config.trigger.threshold_dbfs == -25.0
    assert config.trigger.cooldown_s == 30.0
    assert [action.type for action in config.actions] == [
        "set_default_muted",
        "set_default_volume",
        "set_default_muted",
    ]
    unmute, volume, mute = config.actions
    assert isinstance(unmute, SetDefaultMutedConfig)
    assert unmute.muted is False
    assert unmute.delay_s == 0.0
    assert isinstance(volume, SetDefaultVolumeConfig)
    assert volume.percent == 100.0
    assert isinstance(mute, SetDefaultMutedConfig)
    assert mute.muted is True
    assert mute.delay_s == 29.0


def test_minimal_config_uses_audio_and_volume_defaults(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, BASE_CONFIG))

    assert config.audio.device == "default"
    assert config.audio.device_selector is None
    assert config.audio.block_ms == 50
    assert config.volume.backend == "auto"
    assert config.actions[0].delay_s == 0.0


def test_all_action_types_are_parsed_as_distinct_models(tmp_path: Path) -> None:
    config = load_config(
        write_config(
            tmp_path,
            """
[trigger]
threshold_dbfs = -30
cooldown_s = 2.5

[[actions]]
type = "set_default_volume"
percent = 15

[[actions]]
type = "change_default_volume"
delta_percent = -5

[[actions]]
type = "set_app_volume"
app = "  Spotify  "
percent = 10

[[actions]]
type = "change_app_volume"
app = "firefox"
delta_percent = 12.5

[[actions]]
type = "set_default_muted"
muted = true
delay_s = 29

[[actions]]
type = "set_app_muted"
app = "  Spotify  "
muted = false
delay_s = 1.5
""",
        ),
    )

    assert [action.type for action in config.actions] == [
        "set_default_volume",
        "change_default_volume",
        "set_app_volume",
        "change_app_volume",
        "set_default_muted",
        "set_app_muted",
    ]
    assert isinstance(config.actions[1], ChangeDefaultVolumeConfig)
    assert config.actions[1].delta_percent == -5.0
    app_action = config.actions[2]
    assert isinstance(app_action, SetAppVolumeConfig)
    assert app_action.app == "Spotify"
    mute_action = config.actions[4]
    assert isinstance(mute_action, SetDefaultMutedConfig)
    assert mute_action.muted is True
    assert mute_action.delay_s == 29.0
    app_mute_action = config.actions[5]
    assert isinstance(app_mute_action, SetAppMutedConfig)
    assert app_mute_action.app == "Spotify"
    assert app_mute_action.muted is False
    assert app_mute_action.delay_s == 1.5


@pytest.mark.parametrize(
    ("raw_device", "expected"),
    [
        ('"default"', None),
        ('"DEFAULT"', None),
        ('"  default  "', None),
        ('"USB Microphone"', "USB Microphone"),
        ('"  3 "', 3),
        ('"Stream"', "Stream"),
        ("0", 0),
        ("7", 7),
    ],
)
def test_device_selector_normalization(tmp_path: Path, raw_device: str, expected) -> None:
    text = f"[audio]\ndevice = {raw_device}\n" + BASE_CONFIG
    config = load_config(write_config(tmp_path, text))

    assert config.audio.device_selector == expected


@pytest.mark.parametrize("backend", ["auto", "pactl", "windows", "fake"])
def test_volume_backend_choices(tmp_path: Path, backend: str) -> None:
    text = BASE_CONFIG + f'\n[volume]\nbackend = "{backend}"\n'
    # Put the volume table before the actions array; TOML tables after an array
    # of tables would belong to the last array element.
    text = f'[volume]\nbackend = "{backend}"\n' + BASE_CONFIG
    config = load_config(write_config(tmp_path, text))

    assert config.volume.backend == backend


@pytest.mark.parametrize(
    ("text", "expected_message"),
    [
        ("[trigger]\nthreshold_dbfs = -25\ncooldown_s = 5\n", "actions"),
        ("[trigger]\nthreshold_dbfs = -25\ncooldown_s = 5\nactions = []\n", "actions"),
        (BASE_CONFIG.replace("threshold_dbfs = -25.0\n", ""), "threshold_dbfs"),
        (BASE_CONFIG.replace("cooldown_s = 5.0", "cooldown_s = 0"), "cooldown_s"),
        (BASE_CONFIG.replace("cooldown_s = 5.0", "cooldown_s = -1"), "cooldown_s"),
        (BASE_CONFIG.replace("threshold_dbfs = -25.0", "threshold_dbfs = 0.1"), "threshold_dbfs"),
        (BASE_CONFIG.replace("threshold_dbfs = -25.0", "threshold_dbfs = -121"), "threshold_dbfs"),
        (BASE_CONFIG.replace("percent = 20.0", "percent = 100.1"), "percent"),
        (BASE_CONFIG.replace("percent = 20.0", "percent = -1.0"), "percent"),
        (BASE_CONFIG.replace("percent = 20.0", "percent = 20.0\nextra = true"), "extra"),
        (BASE_CONFIG.replace("set_default_volume", "explode"), "type"),
        (
            BASE_CONFIG.replace(
                'type = "set_default_volume"\npercent = 20.0', 'type = "change_default_volume"'
            ),
            "delta_percent",
        ),
        (
            BASE_CONFIG.replace(
                'type = "set_default_volume"\npercent = 20.0',
                'type = "set_app_volume"\napp = "   "\npercent = 10',
            ),
            "app",
        ),
        (
            BASE_CONFIG.replace(
                'type = "set_default_volume"\npercent = 20.0',
                'type = "change_app_volume"\napp = "x"\ndelta_percent = 101',
            ),
            "delta_percent",
        ),
        (
            BASE_CONFIG.replace("percent = 20.0", "percent = 20.0\ndelay_s = -1"),
            "delay_s",
        ),
        (
            BASE_CONFIG.replace("percent = 20.0", "percent = 20.0\ndelay_s = 86401"),
            "delay_s",
        ),
        (
            BASE_CONFIG.replace(
                'type = "set_default_volume"\npercent = 20.0',
                'type = "set_default_muted"',
            ),
            "muted",
        ),
        (
            BASE_CONFIG.replace(
                'type = "set_default_volume"\npercent = 20.0',
                'type = "set_app_muted"\napp = "   "\nmuted = true',
            ),
            "app",
        ),
    ],
)
def test_invalid_configuration_is_reported(
    tmp_path: Path, text: str, expected_message: str
) -> None:
    path = write_config(tmp_path, text)

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    message = str(exc_info.value)
    assert str(path) in message
    assert expected_message in message


@pytest.mark.parametrize(
    ("section", "content", "expected_message"),
    [
        ("[audio]", 'device = ""', "device"),
        ("[audio]", "device = -1", "device"),
        ("[audio]", "block_ms = 9", "block_ms"),
        ("[audio]", "block_ms = 1001", "block_ms"),
    ],
)
def test_invalid_audio_settings(
    tmp_path: Path,
    section: str,
    content: str,
    expected_message: str,
) -> None:
    text = f"{section}\n{content}\n" + BASE_CONFIG
    with pytest.raises(ConfigError, match=expected_message):
        load_config(write_config(tmp_path, text))


def test_invalid_toml_is_reported(tmp_path: Path) -> None:
    path = write_config(tmp_path, "[trigger\nthreshold = -25\n")

    with pytest.raises(ConfigError, match="Invalid TOML"):
        load_config(path)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.toml"

    with pytest.raises(ConfigError, match="Cannot read config file"):
        load_config(missing)


def test_models_reject_extra_fields_and_unknown_backend(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="backend"):
        load_config(
            write_config(
                tmp_path,
                '[volume]\nbackend = "alsa"\n'
                + BASE_CONFIG.replace(
                    "[trigger]",
                    "[trigger]",
                ),
            ),
        )
    assert AppConfig.model_config["extra"] == "forbid"
