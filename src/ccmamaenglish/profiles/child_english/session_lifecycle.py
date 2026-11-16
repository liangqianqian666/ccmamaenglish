"""Silence thresholds for the session lifecycle.

Two independent thresholds keep a thinking pause from being mistaken for a
child who walked away (``ARCHITECTURE.md`` §2.4):

* ``scaffold_silence_seconds`` (default 2.5 s): a gentle scaffold prompt.
* ``away_silence_seconds`` (default 30.0 s): the child is likely gone. The
  profile re-prompts once; a second unanswered away silence says goodbye.

Both are configurable through this dataclass or the ``CC_*`` environment
overrides. Bad values fail loudly at construction time instead of silently
falling back to a default.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_SCAFFOLD_SILENCE_SECONDS = 2.5
DEFAULT_AWAY_SILENCE_SECONDS = 30.0

SCAFFOLD_SILENCE_SECONDS_ENV = "CC_SCAFFOLD_SILENCE_SECONDS"
AWAY_SILENCE_SECONDS_ENV = "CC_AWAY_SILENCE_SECONDS"


@dataclass(frozen=True)
class SessionLifecycleConfig:
    """Thresholds for scaffolding, re-prompting and gently ending a session."""

    scaffold_silence_seconds: float = DEFAULT_SCAFFOLD_SILENCE_SECONDS
    away_silence_seconds: float = DEFAULT_AWAY_SILENCE_SECONDS

    def __post_init__(self) -> None:
        _require_positive_number(
            self.scaffold_silence_seconds, "scaffold_silence_seconds"
        )
        _require_positive_number(
            self.away_silence_seconds, "away_silence_seconds"
        )
        # A thinking pause can never be classified as "away"; keeping the
        # thresholds ordered makes the lifecycle state machine unambiguous.
        if self.away_silence_seconds <= self.scaffold_silence_seconds:
            raise ValueError(
                "away_silence_seconds must be greater than "
                "scaffold_silence_seconds"
            )

    @classmethod
    def from_env(cls) -> SessionLifecycleConfig:
        """Build a config from defaults plus the ``CC_*`` environment overrides."""
        return cls(
            scaffold_silence_seconds=_env_positive_float(
                SCAFFOLD_SILENCE_SECONDS_ENV, DEFAULT_SCAFFOLD_SILENCE_SECONDS
            ),
            away_silence_seconds=_env_positive_float(
                AWAY_SILENCE_SECONDS_ENV, DEFAULT_AWAY_SILENCE_SECONDS
            ),
        )


def _require_positive_number(value: object, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    if value <= 0:
        raise ValueError(f"{field} must be a positive number")


def _env_positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None
    if value <= 0:
        raise ValueError(
            f"{name} must be a positive number, got {raw!r}"
        ) from None
    return value
