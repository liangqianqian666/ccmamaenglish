"""Constraint cards are read only through the AgentProfile accessor."""

from __future__ import annotations

from typing import Any

import pytest

from ccmamaenglish.profiles.base import AgentProfile, ConstraintCard, validate_level
from ccmamaenglish.profiles.stub import StubProfile


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_validate_level_accepts_levels_one_through_five(level: int) -> None:
    assert validate_level(level) is None


@pytest.mark.parametrize("level", ["1", 1.5, None, True, False])
def test_validate_level_rejects_non_integers(level: Any) -> None:
    with pytest.raises(TypeError):
        validate_level(level)


@pytest.mark.parametrize("level", [0, 6, -1, 99])
def test_validate_level_rejects_out_of_range_levels(level: int) -> None:
    with pytest.raises(ValueError):
        validate_level(level)


def test_stub_implements_the_agent_profile_protocol() -> None:
    assert isinstance(StubProfile(), AgentProfile)


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_every_level_returns_a_complete_card(level: int) -> None:
    card = StubProfile().get_constraint_card(level)

    assert isinstance(card, ConstraintCard)
    assert card.sentence_patterns
    assert card.vocabulary
    assert card.max_sentence_length > 0
    assert card.speed > 0


def test_lower_levels_are_not_faster_than_higher_levels() -> None:
    profile = StubProfile()
    speeds = [profile.get_constraint_card(level).speed for level in range(1, 6)]

    assert speeds == sorted(speeds)


@pytest.mark.parametrize("level", [0, 6, -1, 99])
def test_out_of_range_levels_are_rejected(level: int) -> None:
    with pytest.raises(ValueError):
        StubProfile().get_constraint_card(level)


@pytest.mark.parametrize("level", ["1", 1.5, None, True, False])
def test_non_integer_levels_are_rejected(level: Any) -> None:
    with pytest.raises(TypeError):
        StubProfile().get_constraint_card(level)
