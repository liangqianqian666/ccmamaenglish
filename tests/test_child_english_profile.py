"""Behavior of the real ChildEnglishProfile through the AgentProfile seam."""

from __future__ import annotations

import json
from dataclasses import replace
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from ccmamaenglish.profiles.base import (
    AgentProfile,
    ConstraintCard,
    TurnInstruction,
    Utterance,
    Voice,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.constraint_cards import (
    DATA_FILE,
    DATA_PACKAGE,
    load_constraint_book,
)
from ccmamaenglish.profiles.child_english.voice_config import (
    DEFAULT_VOICE_CONFIG,
    DEFAULT_VOICE_ID,
)


def _clear_level_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CC_CHILD_AGE", raising=False)
    monkeypatch.delenv("CC_INITIAL_LEVEL_OVERRIDE", raising=False)


def _advance_to_conversation(profile: ChildEnglishProfile) -> str:
    """Drive three child turns and return the first conversation-stage prompt."""
    profile.on_session_start()
    for index in range(3):
        profile.on_utterance(
            Utterance("I like it.", confidence=0.9, start=1.0 + index * 2, end=2.0 + index * 2)
        )
    return profile.on_turn_end().system_prompt


def test_default_profile_is_an_agent_profile_at_age_five_level_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)

    profile = ChildEnglishProfile()

    assert isinstance(profile, AgentProfile)
    instruction = profile.on_session_start()
    assert instruction.level == 2
    assert instruction.mode == "immersion"
    assert instruction.guard_mode == "off"
    assert "Level 2" in instruction.system_prompt
    assert "warm-up" in instruction.system_prompt
    assert "hello" in instruction.system_prompt.casefold()
    assert "at most 6 words" in instruction.system_prompt
    # The opening is rapport, not a drilled lesson.
    assert "I see a [n]." not in instruction.system_prompt


def test_turn_end_keeps_the_current_level_until_later_tickets_land(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile()

    first = profile.on_session_start()
    profile.on_utterance(
        Utterance("I see a cat.", confidence=0.9, start=1.0, end=2.0)
    )
    second = profile.on_turn_end()

    # Ticket 08 follows the child's topic, so the hint may move; the level
    # layer (level, prompt, voice, mode) must not.
    assert second.topic_hint == "cat"
    assert second.level == first.level
    assert second.system_prompt == first.system_prompt
    assert second.voice == first.voice
    assert second.mode == first.mode
    assert isinstance(second, TurnInstruction)


def test_conversation_moves_from_warmup_to_child_led_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        initial_level_override=5,
    )

    start = profile.on_session_start()
    assert start.guard_mode == "off"
    assert "warm-up" in start.system_prompt
    assert "I went to [place] yesterday." not in start.system_prompt

    profile.on_utterance(Utterance("Hello", 0.9, 1.0, 2.0))
    warm = profile.on_turn_end()
    assert warm.guard_mode == "off"
    assert "warm-up" in warm.system_prompt

    profile.on_utterance(Utterance("I like it.", 0.9, 3.0, 4.0))
    second = profile.on_turn_end()
    assert second.guard_mode == "off"
    assert "warm-up" in second.system_prompt

    profile.on_utterance(Utterance("I played.", 0.9, 5.0, 6.0))
    conversation = profile.on_turn_end()
    # Prompts, not rewrites, shape the language: Level is a ceiling and the
    # child keeps the lead.
    assert conversation.guard_mode == "off"
    assert "Follow the child's lead" in conversation.system_prompt
    assert "clearly garbled" in conversation.system_prompt
    assert "very short Chinese question" in conversation.system_prompt
    assert "Never answer your own" in conversation.system_prompt
    assert "Speak at or below Level 5" in conversation.system_prompt
    assert "at most 20 words" in conversation.system_prompt
    assert "I went to [place] yesterday." not in conversation.system_prompt


@pytest.mark.parametrize("greeting", ["Hello!", "Hi, I'm Tom."])
def test_a_greeting_after_conversation_still_gets_a_warm_reply(
    monkeypatch: pytest.MonkeyPatch, greeting: str
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        initial_level_override=5,
    )
    profile.on_session_start()
    for index in range(3):
        profile.on_utterance(
            Utterance("I like it.", 0.9, 1.0 + index * 2, 2.0 + index * 2)
        )
    assert profile.on_turn_end().guard_mode == "off"

    profile.on_utterance(Utterance(greeting, 0.9, 9.0, 10.0))
    turn = profile.on_turn_end()

    assert turn.guard_mode == "off"
    assert "warm-up" in turn.system_prompt


def test_conversation_prompt_offers_seed_only_without_a_child_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        initial_level_override=5,
    )
    profile.on_session_start()
    for index in range(3):
        profile.on_utterance(
            Utterance("I like it.", 0.9, 1.0 + index * 2, 2.0 + index * 2)
        )
    no_topic = profile.on_turn_end()
    assert "If the child has no topic" in no_topic.system_prompt

    profile.on_utterance(Utterance("I like dinosaurs.", 0.9, 9.0, 10.0))
    with_topic = profile.on_turn_end()

    assert with_topic.topic_hint == "dinosaurs"
    assert "If the child has no topic" not in with_topic.system_prompt


def test_event_notifications_do_not_change_the_instruction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile()

    first = profile.on_session_start()
    profile.on_silence(3.0)
    profile.on_barge_in()
    profile.on_session_end()

    # ``on_session_start`` carries the proactive greeting; a regular turn does
    # not. Every level/prompt/voice field must still be untouched.
    assert profile.on_turn_end() == replace(first, proactive_text="")


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_every_level_returns_a_complete_constraint_card(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    _clear_level_env(monkeypatch)
    card = ChildEnglishProfile().get_constraint_card(level)

    assert isinstance(card, ConstraintCard)
    assert card.sentence_patterns
    assert card.vocabulary
    assert card.max_sentence_length > 0
    assert card.speed > 0


def test_lower_levels_are_not_faster_than_higher_levels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile()
    speeds = [profile.get_constraint_card(level).speed for level in range(1, 6)]

    assert speeds == sorted(speeds)


@pytest.mark.parametrize("level", [0, 6, -1, 99])
def test_out_of_range_levels_are_rejected(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(ValueError):
        ChildEnglishProfile().get_constraint_card(level)


@pytest.mark.parametrize("level", ["1", 1.5, None, True, False])
def test_non_integer_levels_are_rejected(
    monkeypatch: pytest.MonkeyPatch, level: Any
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(TypeError):
        ChildEnglishProfile().get_constraint_card(level)


def test_voice_comes_from_voice_config_with_the_level_speed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile()

    instruction = profile.on_session_start()

    assert instruction.voice == Voice(
        voice_id=DEFAULT_VOICE_ID,
        speed=DEFAULT_VOICE_CONFIG.speed_by_level[instruction.level],
        pitch=1.0,
    )


def test_child_profile_voice_is_used_when_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ccmamaenglish.profiles.base import ChildProfileInfo

    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        child_profile=ChildProfileInfo(
            profile_id="child-1", name="Mia", age=5, voice_id="longshanshan_v3"
        )
    )

    instruction = profile.on_session_start()

    assert instruction.voice.voice_id == "longshanshan_v3"
    assert instruction.voice.speed == DEFAULT_VOICE_CONFIG.speed_by_level[
        instruction.level
    ]


def test_injected_voice_config_wins_over_the_child_profile_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ccmamaenglish.profiles.base import ChildProfileInfo
    from ccmamaenglish.profiles.child_english.voice_config import VoiceConfig

    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        child_profile=ChildProfileInfo(
            voice_id="longshanshan_v3"
        ),
        voice_config=VoiceConfig(voice_id="custom-voice"),
    )

    assert profile.on_session_start().voice.voice_id == "custom-voice"


def test_unknown_child_profile_voice_falls_back_to_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ccmamaenglish.profiles.base import ChildProfileInfo

    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        child_profile=ChildProfileInfo(voice_id="not-a-voice")
    )

    assert profile.on_session_start().voice.voice_id == DEFAULT_VOICE_ID


def test_voice_config_is_injectable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ccmamaenglish.profiles.child_english.voice_config import VoiceConfig

    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        voice_config=VoiceConfig(voice_id="custom-voice", pitch=1.2)
    )

    voice = profile.on_session_start().voice

    assert voice.voice_id == "custom-voice"
    assert voice.pitch == 1.2
    assert voice.speed == profile.get_constraint_card(2).speed


def test_voice_config_can_override_the_card_speed_per_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ccmamaenglish.profiles.child_english.voice_config import VoiceConfig

    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        initial_level_override=1,
        voice_config=VoiceConfig(speed_by_level={1: 0.55}),
    )

    assert profile.on_session_start().voice.speed == 0.55


@pytest.mark.parametrize(
    ("age", "level"),
    [(3, 1), (4, 1), (5, 2), (6, 2)],
)
def test_age_maps_to_the_conservative_initial_level(
    monkeypatch: pytest.MonkeyPatch, age: int, level: int
) -> None:
    _clear_level_env(monkeypatch)

    profile = ChildEnglishProfile(age=age)

    assert profile.age == age
    assert profile.level == level
    assert profile.on_session_start().level == level


def test_age_can_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    monkeypatch.setenv("CC_CHILD_AGE", "6")

    profile = ChildEnglishProfile()

    assert profile.age == 6
    assert profile.level == 2


@pytest.mark.parametrize("age", [2, 7, 0, -1, 99])
def test_unsupported_ages_are_rejected(
    monkeypatch: pytest.MonkeyPatch, age: int
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(ValueError, match="age must be one of"):
        ChildEnglishProfile(age=age)


@pytest.mark.parametrize("age", ["5", 5.0, True, False])
def test_non_integer_ages_are_rejected(
    monkeypatch: pytest.MonkeyPatch, age: Any
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(TypeError, match="age must be an int"):
        ChildEnglishProfile(age=age)


def test_non_integer_environment_age_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    monkeypatch.setenv("CC_CHILD_AGE", "five")

    with pytest.raises(ValueError, match="CC_CHILD_AGE must be an integer"):
        ChildEnglishProfile()


@pytest.mark.parametrize("level", [1, 5])
def test_initial_level_override_pins_the_level(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    _clear_level_env(monkeypatch)

    profile = ChildEnglishProfile(age=5, initial_level_override=level)

    assert profile.level == level
    instruction = profile.on_session_start()
    assert instruction.level == level
    assert f"Level {level}" in instruction.system_prompt


def test_initial_level_override_can_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    monkeypatch.setenv("CC_INITIAL_LEVEL_OVERRIDE", "5")

    profile = ChildEnglishProfile(age=3)

    assert profile.level == 5


def test_explicit_override_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    monkeypatch.setenv("CC_INITIAL_LEVEL_OVERRIDE", "5")

    profile = ChildEnglishProfile(initial_level_override=1)

    assert profile.level == 1


@pytest.mark.parametrize("level", [0, 6, -1, 99])
def test_out_of_range_overrides_are_rejected(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(ValueError, match="level must be between"):
        ChildEnglishProfile(initial_level_override=level)


@pytest.mark.parametrize("level", ["1", 1.5, True, False])
def test_non_integer_overrides_are_rejected(
    monkeypatch: pytest.MonkeyPatch, level: Any
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(TypeError, match="level must be an int"):
        ChildEnglishProfile(initial_level_override=level)


def test_non_integer_environment_override_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    monkeypatch.setenv("CC_INITIAL_LEVEL_OVERRIDE", "L5")

    with pytest.raises(
        ValueError, match="CC_INITIAL_LEVEL_OVERRIDE must be an integer"
    ):
        ChildEnglishProfile()


def test_invalid_age_is_rejected_even_when_the_level_is_pinned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)

    with pytest.raises(ValueError, match="age must be one of"):
        ChildEnglishProfile(age=9, initial_level_override=1)


_LEVEL_PROMPT_EXPECTATIONS: dict[int, tuple[str, ...]] = {
    1: ("Level 1", "at most 4 words", "0.6-0.7x"),
    2: ("Level 2", "at most 6 words", "0.7-0.8x"),
    3: ("Level 3", "at most 10 words", "0.8x"),
    4: ("Level 4", "at most 14 words", "0.9x"),
    5: ("Level 5", "at most 20 words", "1.0x"),
}


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_every_level_prompt_has_ceiling_and_follow_child_guidance(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(
        initial_level_override=level,
    )
    prompt = _advance_to_conversation(profile)

    assert "Follow the child's lead" in prompt
    for expected in _LEVEL_PROMPT_EXPECTATIONS[level]:
        assert expected in prompt
    # Sentence patterns are offline material, never a live script.
    assert "[n]" not in prompt
    assert "[place]" not in prompt


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_every_level_prompt_mentions_its_sentence_length(
    monkeypatch: pytest.MonkeyPatch, level: int
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(initial_level_override=level)
    card = profile.get_constraint_card(level)

    prompt = profile.on_session_start().system_prompt

    assert f"at most {card.max_sentence_length} words" in prompt


def test_level_one_and_level_five_prompts_are_clearly_different(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_level_env(monkeypatch)
    low_profile = ChildEnglishProfile(
        initial_level_override=1,
    )
    high_profile = ChildEnglishProfile(
        initial_level_override=5,
    )
    low = _advance_to_conversation(low_profile)
    high = _advance_to_conversation(high_profile)

    assert low != high
    assert "Level 1" in low
    assert "Level 5" in high
    assert "at most 4 words" in low
    assert "at most 20 words" in high
    assert "0.6-0.7x" in low
    assert "1.0x" in high
    assert "[n]" not in low
    assert "[place]" not in high


def _bundled_data() -> dict[str, Any]:
    text = resources.files(DATA_PACKAGE).joinpath(DATA_FILE).read_text(
        encoding="utf-8"
    )
    return json.loads(text)


def test_cards_are_data_driven_from_a_json_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_level_env(monkeypatch)
    raw = _bundled_data()
    raw["levels"]["1"]["sentence_patterns"] = ["Magic [n]!"]
    raw["levels"]["1"]["vocabulary"] = ["dragon", "castle"]
    raw["levels"]["1"]["expected_response"] = "one magic word"
    raw["levels"]["1"]["speed_guidance"] = "spellbinding, 0.5x"
    raw["levels"]["1"]["speed"] = 0.5
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    profile = ChildEnglishProfile(
        initial_level_override=1,
        constraint_book=load_constraint_book(path),
    )

    card = profile.get_constraint_card(1)
    prompt = _advance_to_conversation(profile)
    assert card.sentence_patterns == ("Magic [n]!",)
    assert card.vocabulary == ("dragon", "castle")
    assert card.speed == 0.5
    # The card is still data-driven; the live prompt uses its ceiling, not its
    # sentence patterns.
    assert "at most 4 words" in prompt
    assert "spellbinding, 0.5x" in prompt
    assert "Magic [n]!" not in prompt


def test_age_map_is_data_driven_from_the_json_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_level_env(monkeypatch)
    raw = _bundled_data()
    raw["age_initial_level"]["5"] = 4
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    profile = ChildEnglishProfile(
        age=5, constraint_book=load_constraint_book(path)
    )

    assert profile.level == 4


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda raw: raw.pop("levels"), id="missing-levels"),
        pytest.param(lambda raw: raw["levels"].pop("5"), id="missing-a-level"),
        pytest.param(
            lambda raw: raw["levels"].__setitem__("6", raw["levels"]["5"]),
            id="extra-level",
        ),
        pytest.param(
            lambda raw: raw["levels"]["1"].__setitem__(
                "sentence_patterns", []
            ),
            id="empty-patterns",
        ),
        pytest.param(
            lambda raw: raw["levels"]["1"].pop("vocabulary"),
            id="missing-vocabulary",
        ),
        pytest.param(
            lambda raw: raw["levels"]["1"].__setitem__(
                "max_sentence_length", 0
            ),
            id="bad-length",
        ),
        pytest.param(
            lambda raw: raw["levels"]["1"].__setitem__("speed", 0),
            id="bad-speed",
        ),
        pytest.param(
            lambda raw: raw.pop("age_initial_level"),
            id="missing-age-map",
        ),
        pytest.param(
            lambda raw: raw["age_initial_level"].__setitem__("3", 9),
            id="bad-age-level",
        ),
    ],
)
def test_invalid_card_data_is_rejected_clearly(
    tmp_path: Path, mutate: Any
) -> None:
    raw = _bundled_data()
    mutate(raw)
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValueError):
        load_constraint_book(path)


def test_invalid_json_is_rejected_clearly(tmp_path: Path) -> None:
    path = tmp_path / "cards.json"
    path.write_text("not json", encoding="utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        load_constraint_book(path)
