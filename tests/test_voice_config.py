"""Calibrated CosyVoice voice and L1-L5 speed map.

The expected values come from two independent sources of truth: the ADR speed
targets (ARCHITECTURE.md §2.1) and the level cards in
``data/constraint_cards.json``. The tests stay audio- and network-free.
"""

from __future__ import annotations

import pytest

from ccmamaenglish.config import DEFAULT_TTS_VOICE_ID
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.constraint_cards import (
    load_constraint_book,
)
from ccmamaenglish.profiles.child_english.voice_config import (
    DEFAULT_VOICE_CONFIG,
    DEFAULT_VOICE_ID,
    VoiceConfig,
)

# Official cosyvoice-v3-flash system voices tagged 中文（普通话）+ 英文,
# Beijing region, and vetted for a warm adult-female delivery in the ticket 05
# research note.
CANDIDATE_VOICE_IDS = frozenset(
    {"longyingling_v3", "longyuan_v3", "longwan_v3"}
)

# ADR §2.1 target multiplier windows.
ADR_SPEED_TARGETS: dict[int, tuple[float, float]] = {
    1: (0.6, 0.7),
    2: (0.7, 0.8),
    3: (0.8, 0.8),
    4: (0.9, 0.9),
    5: (1.0, 1.0),
}

# CosyVoice run-task ``rate`` is a multiplier in this closed range.
API_RATE_MIN = 0.5
API_RATE_MAX = 2.0


def test_default_voice_is_a_warm_female_candidate() -> None:
    assert DEFAULT_VOICE_CONFIG.voice_id == DEFAULT_VOICE_ID
    assert DEFAULT_VOICE_ID == DEFAULT_TTS_VOICE_ID
    assert DEFAULT_VOICE_ID in CANDIDATE_VOICE_IDS
    assert DEFAULT_VOICE_ID != "longanyang"


def test_tts_voice_env_overrides_the_neutral_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TTS_VOICE", "custom-voice")

    assert VoiceConfig().voice_id == "custom-voice"


def test_profile_uses_the_tts_voice_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TTS_VOICE", "custom-voice")
    monkeypatch.delenv("CC_INITIAL_LEVEL_OVERRIDE", raising=False)

    assert ChildEnglishProfile().on_session_start().voice.voice_id == "custom-voice"


def test_default_speed_map_covers_levels_1_to_5() -> None:
    assert set(DEFAULT_VOICE_CONFIG.speed_by_level) == {1, 2, 3, 4, 5}


def test_default_speed_map_is_non_decreasing() -> None:
    speeds = [
        DEFAULT_VOICE_CONFIG.speed_by_level[level] for level in range(1, 6)
    ]

    assert speeds == sorted(speeds)


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_default_speeds_are_within_the_api_rate_range(level: int) -> None:
    speed = DEFAULT_VOICE_CONFIG.speed_by_level[level]

    assert API_RATE_MIN <= speed <= API_RATE_MAX


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_default_speeds_match_the_level_cards(level: int) -> None:
    card = load_constraint_book().card(level)

    assert DEFAULT_VOICE_CONFIG.speed_by_level[level] == card.speed


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_default_speeds_hit_the_adr_targets(level: int) -> None:
    low, high = ADR_SPEED_TARGETS[level]
    speed = DEFAULT_VOICE_CONFIG.speed_by_level[level]

    assert low <= speed <= high


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_profile_returns_the_calibrated_voice_and_speed(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    monkeypatch.delenv("CC_INITIAL_LEVEL_OVERRIDE", raising=False)
    profile = ChildEnglishProfile(initial_level_override=level)

    voice = profile.on_session_start().voice

    assert voice.voice_id == DEFAULT_VOICE_ID
    assert voice.speed == DEFAULT_VOICE_CONFIG.speed_by_level[level]
