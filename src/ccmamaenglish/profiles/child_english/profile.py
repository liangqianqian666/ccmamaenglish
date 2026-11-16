"""Orchestrator for the child-English profile.

This class is the only place that ties the submodules together: it resolves the
initial level from age or an override, asks ``constraint_cards`` for the card
and prompt, and asks ``voice_config`` for the turn's voice. The four
single-responsibility submodules never import each other's internals.

Tickets 06/08/09 extend the behavior behind this unchanged ``AgentProfile``
seam: this slice keeps the level fixed for the whole session and simply returns
the same deterministic instruction for every turn.
"""

from __future__ import annotations

import os

from ..base import (
    ConstraintCard,
    Mode,
    TurnInstruction,
    Utterance,
    validate_level,
)
from .constraint_cards import ConstraintBook, load_constraint_book
from .voice_config import DEFAULT_VOICE_CONFIG, VoiceConfig

DEFAULT_AGE = 5
AGE_ENV = "CC_CHILD_AGE"
LEVEL_OVERRIDE_ENV = "CC_INITIAL_LEVEL_OVERRIDE"


def _env_int(name: str) -> int | None:
    """Read an optional integer environment variable.

    Returns ``None`` when unset or empty. A non-integer value is a configuration
    error, surfaced with the variable name rather than silently defaulted.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _resolve_age(age: int | None) -> int:
    value = _env_int(AGE_ENV) if age is None else age
    return DEFAULT_AGE if value is None else value


def _resolve_override(initial_level_override: int | None) -> int | None:
    value = (
        _env_int(LEVEL_OVERRIDE_ENV)
        if initial_level_override is None
        else initial_level_override
    )
    if value is not None:
        validate_level(value)
    return value


class ChildEnglishProfile:
    """Level-constrained child English coach behind the AgentProfile seam."""

    def __init__(
        self,
        *,
        age: int | None = None,
        initial_level_override: int | None = None,
        constraint_book: ConstraintBook | None = None,
        voice_config: VoiceConfig = DEFAULT_VOICE_CONFIG,
        mode: Mode = "immersion",
        topic_hint: str = "",
    ) -> None:
        self._book = constraint_book or load_constraint_book()
        self._age = _resolve_age(age)
        # Validate age even when an override pins the level: a bad age in the
        # environment should fail loudly, not sit dormant until the override
        # is removed.
        age_level = self._book.level_for_age(self._age)
        override = _resolve_override(initial_level_override)
        self._level = override if override is not None else age_level
        self._voice_config = voice_config
        self._mode = mode
        self._topic_hint = topic_hint

    @property
    def age(self) -> int:
        """The configured child age (used to derive the starting level)."""
        return self._age

    @property
    def level(self) -> int:
        """The current level (fixed for this ticket's slice)."""
        return self._level

    def on_session_start(self) -> TurnInstruction:
        return self._instruction()

    def on_utterance(self, utterance: Utterance) -> None:
        """Signal classification and upgrades land in ticket 06."""

    def on_silence(self, duration: float) -> None:
        """Silence policy lands in tickets 06/09/10."""

    def on_barge_in(self) -> None:
        """Barge-in policy lands with the scaffolding ladder (ticket 09)."""

    def on_turn_end(self) -> TurnInstruction:
        return self._instruction()

    def on_session_end(self) -> None:
        """Session reporting lands in ticket 11."""

    def get_constraint_card(self, level: int) -> ConstraintCard:
        """Return the static card for level 1-5, like StubProfile does."""
        return self._book.card(level)

    def _instruction(self) -> TurnInstruction:
        card = self._book.card(self._level)
        return TurnInstruction(
            system_prompt=self._book.render_prompt(self._level),
            voice=self._voice_config.voice_for_level(self._level, card.speed),
            level=self._level,
            mode=self._mode,
            topic_hint=self._topic_hint,
        )
