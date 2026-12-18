"""Action protocol."""

from __future__ import annotations

from typing import Protocol

from dog_trainer.volume.service import VolumeService


class Action(Protocol):
    """One side effect executed in response to a trigger."""

    @property
    def description(self) -> str:
        """Human-readable description used in logs and outcome events."""
        ...

    def execute(self, volumes: VolumeService) -> None:
        """Perform the action, raising on failure."""
        ...
