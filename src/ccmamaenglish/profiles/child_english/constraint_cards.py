"""Level 1-5 constraint cards, loaded from package data.

Cards are data, not code: adding or removing sentence patterns or vocabulary
means editing ``data/constraint_cards.json``, never this module. The file also
holds the age -> initial-level map so the conservative default can be adjusted
without a code change.

This module is the only place that knows the data's on-disk shape. It exposes
the seam-facing :class:`ConstraintCard` and a deterministic prompt renderer;
the :class:`ChildEnglishProfile` orchestrator decides when to use them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from ..base import ConstraintCard, MAX_LEVEL, MIN_LEVEL, validate_level

DATA_PACKAGE = "ccmamaenglish.profiles.child_english"
DATA_FILE = "data/constraint_cards.json"


@dataclass(frozen=True)
class LevelSpec:
    """One level's raw card fields, including prompt-only metadata."""

    level: int
    sentence_patterns: tuple[str, ...]
    vocabulary: tuple[str, ...]
    max_sentence_length: int
    speed: float
    expected_response: str
    speed_guidance: str

    def to_constraint_card(self) -> ConstraintCard:
        """Project onto the stable seam type the gateway knows."""
        return ConstraintCard(
            sentence_patterns=self.sentence_patterns,
            vocabulary=self.vocabulary,
            max_sentence_length=self.max_sentence_length,
            speed=self.speed,
        )


@dataclass(frozen=True)
class ConstraintBook:
    """All level cards plus the age -> initial-level map."""

    levels: Mapping[int, LevelSpec]
    age_initial_level: Mapping[int, int]

    def level_for_age(self, age: int) -> int:
        """Return the conservative initial level for ``age``."""
        if isinstance(age, bool) or not isinstance(age, int):
            raise TypeError(f"age must be an int, got {type(age).__name__}")
        try:
            return self.age_initial_level[age]
        except KeyError:
            ages = ", ".join(str(key) for key in sorted(self.age_initial_level))
            raise ValueError(f"age must be one of {ages}, got {age}") from None

    def spec(self, level: int) -> LevelSpec:
        """Return the full level spec, validating the level first."""
        validate_level(level)
        try:
            return self.levels[level]
        except KeyError:
            levels = ", ".join(str(key) for key in sorted(self.levels))
            raise ValueError(f"level must be one of {levels}, got {level}") from None

    def card(self, level: int) -> ConstraintCard:
        """Return the seam-facing card for ``level``."""
        return self.spec(level).to_constraint_card()

    def render_prompt(self, level: int) -> str:
        """Render the deterministic system prompt for one level."""
        spec = self.spec(level)
        patterns = " | ".join(spec.sentence_patterns)
        vocabulary = ", ".join(spec.vocabulary)
        return "\n".join(
            (
                "You are CC Mama, a warm English teacher for a young child.",
                f"You are speaking at Level {spec.level}.",
                f"Use only these sentence patterns: {patterns}",
                f"Use words from this vocabulary pool: {vocabulary}",
                (
                    "Keep each sentence to at most "
                    f"{spec.max_sentence_length} words."
                ),
                f"Expect the child to answer with: {spec.expected_response}",
                f"Speaking speed: {spec.speed_guidance}",
                "Stay inside these patterns, words, and sentence lengths in every reply.",
            )
        )


def _require_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{field} must be a non-empty list")
    if not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{field} must contain non-empty strings")
    return tuple(value)


def _require_positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _require_positive_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{field} must be a positive number")
    return float(value)


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _parse_level(level_key: str, raw: Any) -> LevelSpec:
    if not isinstance(raw, dict):
        raise ValueError(f"level {level_key} must be an object")
    try:
        level = int(level_key)
    except ValueError:
        raise ValueError(f"level keys must be integers, got {level_key!r}") from None
    validate_level(level)
    return LevelSpec(
        level=level,
        sentence_patterns=_require_list(
            raw.get("sentence_patterns"), f"level {level}.sentence_patterns"
        ),
        vocabulary=_require_list(
            raw.get("vocabulary"), f"level {level}.vocabulary"
        ),
        max_sentence_length=_require_positive_int(
            raw.get("max_sentence_length"), f"level {level}.max_sentence_length"
        ),
        speed=_require_positive_number(raw.get("speed"), f"level {level}.speed"),
        expected_response=_require_text(
            raw.get("expected_response"), f"level {level}.expected_response"
        ),
        speed_guidance=_require_text(
            raw.get("speed_guidance"), f"level {level}.speed_guidance"
        ),
    )


def _parse_age_map(raw: Any) -> dict[int, int]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError("age_initial_level must be a non-empty object")
    ages: dict[int, int] = {}
    for age_key, level_value in raw.items():
        try:
            age = int(age_key)
        except (TypeError, ValueError):
            raise ValueError(
                f"age_initial_level keys must be integers, got {age_key!r}"
            ) from None
        validate_level(level_value)
        ages[age] = level_value
    return ages


def _parse(raw: Any) -> ConstraintBook:
    if not isinstance(raw, dict):
        raise ValueError("constraint card data must be a JSON object")
    raw_levels = raw.get("levels")
    if not isinstance(raw_levels, dict):
        raise ValueError("constraint card data must contain a 'levels' object")

    parsed_levels = (
        _parse_level(str(level_key), value)
        for level_key, value in raw_levels.items()
    )
    levels = {spec.level: spec for spec in parsed_levels}
    expected_levels = set(range(MIN_LEVEL, MAX_LEVEL + 1))
    if set(levels) != expected_levels:
        missing = sorted(expected_levels - set(levels))
        extra = sorted(set(levels) - expected_levels)
        raise ValueError(
            "levels must cover 1-5 exactly; "
            f"missing={missing}, unexpected={extra}"
        )

    return ConstraintBook(
        levels=levels,
        age_initial_level=_parse_age_map(raw.get("age_initial_level")),
    )


def load_constraint_book(path: str | Path | None = None) -> ConstraintBook:
    """Load cards from ``path`` or from this package's bundled JSON."""
    if path is None:
        text = resources.files(DATA_PACKAGE).joinpath(DATA_FILE).read_text(
            encoding="utf-8"
        )
    else:
        text = Path(path).read_text(encoding="utf-8")

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"constraint card data is not valid JSON: {error}") from error
    return _parse(raw)
