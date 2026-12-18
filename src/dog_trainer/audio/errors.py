"""Audio capture errors."""

from __future__ import annotations


class AudioCaptureError(Exception):
    """The audio input could not be queried, opened, or read."""
