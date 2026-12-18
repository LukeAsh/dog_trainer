# dog-trainer

Listen to the microphone in the background and change the system or per-app
volume when the sound level gets loud enough. A typical use is lowering the
music when a dog barks.

- Python 3.12 (managed with [uv](https://docs.astral.sh/uv/))
- Linux (PulseAudio or PipeWire's Pulse server via `pactl`) and Windows
  (Core Audio via `pycaw`)
- Event-driven pipeline: capture -> RMS level meter -> trigger policy ->
  serial action worker -> volume backend

## Behavior

1. Microphone audio is captured on a background thread in short mono blocks
   (default 50 ms) and published as immutable events.
2. Each block's RMS level is converted to dBFS (0 dBFS is digital full scale,
   silence is floored at -120 dBFS).
3. The trigger starts **armed**. When an armed sample has
   `level_dbfs >= threshold_dbfs`, the trigger fires and enters a cooldown.
4. During cooldown all samples are ignored. When `cooldown_s` has elapsed, the
   trigger re-arms unconditionally; if the next sample is still loud, it fires
   again. Continuous noise therefore retriggers at most once per cooldown.
5. Every configured action runs in order on one background worker thread.
   A failing action is logged and published as `ActionFailed`; remaining
   actions still run.

There is no automatic volume restore, hysteresis, level-mapped volume, GUI, or
hot device switching. Changing microphones requires selecting a different
device in configuration and restarting.

## Installation

### With uv (recommended)

```bash
uv sync
```

This creates `.venv` and installs the `dog-trainer` command. Run it as
`uv run dog-trainer ...` or activate `.venv` first.

To install as a standalone tool instead:

```bash
uv tool install .
```

### Operating system prerequisites

**Linux**

- PortAudio: `sudo apt install libportaudio2` (Debian/Ubuntu) or your
  distribution's equivalent.
- `pactl`: usually provided by `pulseaudio-utils` on Debian/Ubuntu
  (or the PulseAudio/PipeWire client utilities package).
- A running PulseAudio server or PipeWire with its Pulse compatibility server.
  Most desktop Linux installations already provide one.

**Windows**

- Use a normal native Windows Python 3.12 environment (for example with uv).
  `uv sync` installs the Windows-only `pycaw` and `comtypes` dependencies.
- The `sounddevice` wheel bundles PortAudio on Windows, so no separate audio
  library is needed.
- The Windows backend must run under Windows Python. It cannot run from WSL2,
  because WSL2 has no access to Windows Core Audio sessions. Likewise, a
  microphone visible in Windows is only available to a Linux runtime if the
  Linux environment (or a separate Linux desktop session) sees it as a
  capture device.

### Choosing devices, including Bluetooth

`dog-trainer` uses the operating system's default input device when
`audio.device = "default"` (the default). To use a Bluetooth headset
microphone, pair and connect it in the OS settings and make it the default
input, or list devices with `dog-trainer devices` and select its index or part
of its name in the config.

If PipeWire/PulseAudio is not running or PortAudio cannot be loaded, commands
exit with a clear error. The application never silently falls back to a
non-functional or fake backend: `--backend fake` / `backend = "fake"` must be
requested explicitly (useful for demos and tests).

## Configuration

Copy `config.example.toml` to `dog-trainer.toml` and edit it:

```toml
[audio]
device = "default"   # "default", an index, or part of a device name
block_ms = 50        # 10-1000 ms audio blocks

[volume]
backend = "auto"     # "auto", "pactl", "windows", or "fake"

[trigger]
threshold_dbfs = -25.0  # -120..0 dBFS RMS threshold
cooldown_s = 5.0        # seconds before re-arming

[[actions]]
type = "set_default_volume"
percent = 20.0

[[actions]]
type = "change_app_volume"
app = "Spotify"
delta_percent = -15.0
```

- Unknown keys and missing required fields are rejected at startup.
- `actions` must contain at least one action.
- `set_default_volume` / `change_default_volume` take `percent` /
  `delta_percent`.
- `set_app_volume` / `change_app_volume` take `app` plus `percent` /
  `delta_percent`.
- Percentages are clamped to 0-100. Relative changes use the current volume.

`dog-trainer run` reads `dog-trainer.toml` from the current directory by
default; use `-c/--config PATH` to choose another file. `--backend` and
`--device` override the config for that run.

## Commands

```bash
# Run the trigger loop (Ctrl+C stops it and drains queued actions)
dog-trainer run --config config.example.toml

# See live microphone levels in dBFS to choose a threshold
dog-trainer monitor
dog-trainer monitor --device "USB Microphone" --block-ms 25

# List input-capable devices; * marks the OS/PortAudio default input
dog-trainer devices

# Inspect and change volume
dog-trainer volume get
dog-trainer volume set 40
dog-trainer volume change -10
dog-trainer apps
dog-trainer volume get --app Spotify
dog-trainer volume set --app Spotify 30
dog-trainer volume change --app spotify.exe -15

# Check Python, capture devices, and the selected volume backend
dog-trainer doctor
```

`volume` and `apps` accept `--backend` to override the configured backend;
`run` accepts `--config`, `--backend`, and `--device` for a single invocation.
Use `--help` on any subcommand for all options.

### App matching

Per-app actions match active audio streams/sessions by normalized,
case-insensitive **exact** comparison against the app/display name or the
executable name. Directory components and a trailing `.exe` are stripped, so
`Spotify`, `spotify`, `Spotify.exe`, and
`C:\Program Files\Spotify\Spotify.exe` all match each other. All matching
streams are changed. If no active stream matches, the action fails with
`AppNotFoundError` (other actions still run). Matching is exact rather than a
substring search; use `dog-trainer apps` to see active names.

## Development

```bash
uv sync
uv run ruff format .        # or --check in CI
uv run ruff check .
uv run mypy
uv run pytest --cov=dog_trainer
uv build
```

Run the opt-in real-audio checks on a machine with audio hardware and a
running audio server:

```bash
DOG_TRAINER_RUN_INTEGRATION=1 uv run pytest -m integration
```

Tests that do not need hardware use the fake volume backend and a synthetic
audio source. The Windows backend's mapping logic is tested through a fake
facade on all platforms; COM/pycaw code runs only on Windows.

### Manual verification checklist (real audio)

- `dog-trainer doctor` reports `[ok]` for input and the volume backend.
- `dog-trainer devices` lists the expected microphone and marks the default.
- `dog-trainer monitor` moves when you speak and stays low in silence.
- `dog-trainer apps` shows active music apps; `volume get/set/change` works
  for the default output and for a specific app.
- `dog-trainer run` with a low threshold (`-40 dBFS`) clap triggers the
  configured actions once, then not again until the cooldown has elapsed.
- On Windows, repeat with a native Windows Python environment; on Linux, try
  both PulseAudio and PipeWire if available.

## Project layout

```
src/dog_trainer/
  audio/        device discovery, microphone capture source, RMS level meter
  volume/       backend protocol, service helpers, fake/pactl/windows backends
  actions/      action definitions and background serial dispatcher
  bus.py        typed synchronous publish/subscribe event bus
  events.py     event dataclasses
  clock.py      monotonic clock abstraction
  trigger.py    armed/cooldown trigger policy
  config.py     TOML loading and pydantic validation
  runtime.py    composition root and lifecycle/signal handling
  cli.py        argument parsing and subcommands
```

## Limitations

- Linux and Windows only; other platforms use the explicit fake backend for
  demos or fail with an explanatory error.
- macOS is not supported because no volume backend is provided.
- Volume changes are not restored automatically afterwards.
- The microphone device is selected once at startup; hot-switching input
  devices is not supported in this version.
