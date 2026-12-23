"""Session lifecycle: opening greeting, thinking pauses, and gentle goodbyes.

Everything here is driven through the ``AgentProfile`` seam with no audio or
network. Thresholds and the clock are injected so the tests are deterministic.
"""

from __future__ import annotations

from typing import Any

import pytest

from ccmamaenglish.profiles.base import (
    AgentProfile,
    SessionLifecycleConfig,
    TurnInstruction,
    Utterance,
    Voice,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.scaffolding import LadderStep
from ccmamaenglish.profiles.stub import StubProfile

_ENV_VARS = (
    "CC_CHILD_AGE",
    "CC_INITIAL_LEVEL_OVERRIDE",
    "CC_FLUENT_UPGRADE_STREAK",
    "CC_STUCK_SILENCE_STREAK",
    "CC_LONG_SILENCE_SECONDS",
    "CC_LOW_CONFIDENCE_THRESHOLD",
    "CC_SCAFFOLD_SILENCE_SECONDS",
    "CC_AWAY_SILENCE_SECONDS",
    "CC_AWAY_GRACE_SECONDS",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class FakeClock:
    """A clock that returns queued times and counts how often it is read."""

    def __init__(self, *times: float) -> None:
        self._times = list(times)
        self.calls = 0

    def __call__(self) -> float:
        self.calls += 1
        return self._times.pop(0)


def _utterance(transcript: str = "I see a cat.") -> Utterance:
    return Utterance(transcript, confidence=0.9, start=100.0, end=101.0)


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_opening_greeting_is_warm_level_appropriate_and_seeds_an_activity(
    level: int,
) -> None:
    profile = ChildEnglishProfile(initial_level_override=level)

    instruction = profile.on_session_start()

    card = profile.get_constraint_card(level)
    text = instruction.proactive_text
    assert text
    assert instruction.end_session is False
    assert instruction.guard_mode == "off"
    assert len(text.split()) <= card.max_sentence_length
    # A warm hello, not a drilled lesson question.
    assert text.casefold().startswith(("hi", "hello"))
    assert "?" in text
    # The cold-start activity is still seeded for the following turns.
    assert instruction.topic_hint


def test_level_five_opening_is_warm_and_does_not_interrogate() -> None:
    profile = ChildEnglishProfile(initial_level_override=5)

    text = profile.on_session_start().proactive_text.casefold()

    assert "good to chat with you" in text
    assert "how is your day" in text
    # The past-tense theme arrives through the later bridge, not the opening.
    assert "yesterday" not in text


def test_level_one_opening_is_a_complete_sentence() -> None:
    profile = ChildEnglishProfile(initial_level_override=1)

    text = profile.on_session_start().proactive_text

    assert text == "Hi! How are you?"


def test_session_start_records_the_injected_clock_time() -> None:
    clock = FakeClock(123.4)
    profile = ChildEnglishProfile(clock=clock)

    assert profile.session_started_at is None
    instruction = profile.on_session_start()

    assert instruction.proactive_text
    assert profile.session_started_at == 123.4
    assert profile.session_ended is False
    assert profile.session_ended_at is None


@pytest.mark.parametrize("duration", [0.0, 1.0, 2.0, 2.4])
def test_silence_below_the_scaffold_threshold_returns_none(
    duration: float,
) -> None:
    profile = ChildEnglishProfile()
    profile.on_session_start()

    assert profile.on_silence(duration) is None


@pytest.mark.parametrize("duration", [2.5, 2.75, 3.0])
def test_a_thinking_pause_triggers_a_proactive_scaffold_without_ending(
    duration: float,
) -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    instruction = profile.on_silence(duration)

    assert instruction is not None
    assert instruction.proactive_text
    assert instruction.end_session is False
    # A thinking pause is not an away event and never touches the level layer.
    assert instruction.level == start.level
    assert instruction.system_prompt == start.system_prompt
    assert instruction.voice == start.voice
    assert instruction.topic_hint == start.topic_hint
    assert profile.level == start.level
    card = profile.get_constraint_card(start.level)
    assert len(instruction.proactive_text.split()) <= card.max_sentence_length


def test_first_away_silence_re_prompts_with_a_new_activity_without_ending() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    instruction = profile.on_silence(90.0)

    assert instruction is not None
    assert instruction.end_session is False
    assert instruction.proactive_text
    # ``reprompt`` rotates the activity pool and leaves the level untouched.
    assert instruction.topic_hint != start.topic_hint
    assert instruction.level == start.level
    assert instruction.system_prompt == start.system_prompt
    assert instruction.voice == start.voice
    card = profile.get_constraint_card(start.level)
    assert len(instruction.proactive_text.split()) <= card.max_sentence_length


def test_a_second_unanswered_away_silence_says_goodbye_and_ends() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()
    first = profile.on_silence(90.0)
    assert first is not None
    assert first.end_session is False

    goodbye = profile.on_silence(90.0)

    assert goodbye is not None
    assert goodbye.end_session is True
    assert goodbye.proactive_text
    assert "bye" in goodbye.proactive_text.casefold()
    assert goodbye.level == start.level
    assert goodbye.system_prompt == start.system_prompt
    assert goodbye.voice == start.voice
    card = profile.get_constraint_card(start.level)
    assert len(goodbye.proactive_text.split()) <= card.max_sentence_length


def test_a_child_utterance_resets_the_away_state_and_prevents_the_goodbye() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()
    first = profile.on_silence(90.0)
    assert first is not None and first.end_session is False

    profile.on_utterance(_utterance())
    second = profile.on_silence(90.0)

    assert second is not None
    assert second.end_session is False
    assert second.topic_hint != first.topic_hint
    assert profile.session_ended is False


def test_thresholds_can_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_SCAFFOLD_SILENCE_SECONDS", "1.0")
    monkeypatch.setenv("CC_AWAY_SILENCE_SECONDS", "5.0")
    profile = ChildEnglishProfile()
    profile.on_session_start()

    assert profile.on_silence(0.9) is None
    assert profile.on_silence(1.0) is not None
    re_prompt = profile.on_silence(5.0)
    assert re_prompt is not None and re_prompt.end_session is False
    goodbye = profile.on_silence(5.0)
    assert goodbye is not None and goodbye.end_session is True


def test_an_explicit_lifecycle_config_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_SCAFFOLD_SILENCE_SECONDS", "1.0")
    monkeypatch.setenv("CC_AWAY_SILENCE_SECONDS", "5.0")
    profile = ChildEnglishProfile(
        lifecycle_config=SessionLifecycleConfig(
            scaffold_silence_seconds=4.0,
            away_silence_seconds=50.0,
        )
    )
    profile.on_session_start()

    assert profile.on_silence(2.0) is None
    assert profile.on_silence(4.0) is not None
    assert profile.on_silence(50.0) is not None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"scaffold_silence_seconds": 0.0},
        {"scaffold_silence_seconds": -1.0},
        {"away_silence_seconds": 0.0},
        {"away_silence_seconds": -30.0},
        {"scaffold_silence_seconds": 30.0, "away_silence_seconds": 30.0},
        {"scaffold_silence_seconds": 40.0, "away_silence_seconds": 30.0},
        {"scaffold_silence_seconds": "2.5"},
        {"away_silence_seconds": True},
        {"away_grace_seconds": 0.0},
        {"away_grace_seconds": -1.0},
        {"away_grace_seconds": "soon"},
    ],
)
def test_invalid_lifecycle_config_is_rejected(kwargs: dict[str, Any]) -> None:
    with pytest.raises((TypeError, ValueError)):
        SessionLifecycleConfig(**kwargs)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CC_SCAFFOLD_SILENCE_SECONDS", "soon"),
        ("CC_SCAFFOLD_SILENCE_SECONDS", "0"),
        ("CC_AWAY_SILENCE_SECONDS", "later"),
        ("CC_AWAY_SILENCE_SECONDS", "-5"),
        ("CC_AWAY_GRACE_SECONDS", "later"),
        ("CC_AWAY_GRACE_SECONDS", "0"),
    ],
)
def test_invalid_environment_thresholds_are_rejected_clearly(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        ChildEnglishProfile()


def test_on_session_end_records_the_end_time_exactly_once() -> None:
    clock = FakeClock(100.0, 200.0)
    profile = ChildEnglishProfile(clock=clock)
    profile.on_session_start()

    profile.on_session_end()
    profile.on_session_end()

    assert profile.session_started_at == 100.0
    assert profile.session_ended_at == 200.0
    assert profile.session_ended is True
    assert clock.calls == 2


def test_turn_instruction_defaults_preserve_ordinary_turn_constructions() -> None:
    instruction = TurnInstruction(
        system_prompt="prompt",
        voice=Voice("voice"),
        level=2,
        mode="immersion",
    )

    assert instruction.proactive_text == ""
    assert instruction.end_session is False
    assert instruction == TurnInstruction(
        system_prompt="prompt",
        voice=Voice("voice"),
        level=2,
        mode="immersion",
        proactive_text="",
        end_session=False,
    )


def test_stub_profile_still_satisfies_the_seam_and_returns_none_for_silence() -> None:
    profile = StubProfile()

    assert isinstance(profile, AgentProfile)
    assert profile.on_silence(30.0) is None
    assert profile.observe_silence(30.0) is None


def test_observe_silence_records_the_actual_gap_without_proactive_state() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    profile.observe_silence(60.0)

    # Classification only: the actual gap is recorded, but no re-prompt,
    # goodbye or topic rotation is armed.
    assert profile.silences[-1].duration == 60.0
    assert profile.session_ended is False
    assert profile.on_turn_end().topic_hint == start.topic_hint


def test_timer_on_silence_checkpoints_are_not_recorded_as_silence() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()

    assert profile.on_silence(2.5) is not None
    assert profile.on_silence(90.0) is not None

    # Timer checkpoints are lifecycle decisions, not observed gaps.
    assert profile.silences == ()
    assert profile.build_parent_report()["metrics"]["silence_total_ms"] == 0


def test_a_sixty_second_absence_reports_sixty_seconds_not_timer_checkpoints() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()

    # The gateway's 2.5s/90s checkpoints are proactive-only.
    profile.on_silence(2.5)
    profile.on_silence(90.0)
    # The actual gap is observed once, when the child re-engages.
    profile.observe_silence(60.0)

    metrics = profile.build_parent_report()["metrics"]
    assert metrics["silence_total_ms"] == 60000


def test_observed_silence_defers_a_ladder_topic_reset_to_the_next_turn() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    # Four long observations reach the ladder's reset rung, but observation
    # itself must never rotate the topic.
    for _ in range(4):
        profile.observe_silence(3.0)
    assert profile.dump_state()["topics"]["topic"] == start.topic_hint

    turn = profile.on_turn_end()
    assert turn.topic_hint != start.topic_hint
    assert turn.level == start.level
    assert turn.voice == start.voice


def test_a_long_gap_followed_by_speech_never_rotates_the_topic_or_arms_goodbye() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    profile.observe_silence(45.0)
    profile.on_utterance(
        Utterance("这是苹果。", confidence=0.9, start=50.0, end=51.0)
    )
    turn = profile.on_turn_end()

    assert profile.session_ended is False
    assert turn.topic_hint == start.topic_hint
    # The away cycle still starts from the top: re-prompt, not goodbye.
    away = profile.on_silence(30.0)
    assert away is not None and away.end_session is False


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        (1, "one English word"),
        (2, "a short English phrase"),
        (3, "a short English sentence"),
        (4, "a complete English sentence"),
        (5, "two or three English sentences"),
    ],
)
def test_partial_success_elicits_english_on_the_next_instruction(
    level: int, expected: str
) -> None:
    profile = ChildEnglishProfile(initial_level_override=level)
    start = profile.on_session_start()

    profile.on_utterance(
        Utterance("这是苹果。", confidence=0.9, start=1.0, end=2.0)
    )
    turn = profile.on_turn_end()

    # Acknowledge the understanding, then gently invite English at this level.
    assert "answered in Chinese" in turn.system_prompt
    assert expected in turn.system_prompt
    assert turn.system_prompt.startswith(start.system_prompt)
    # It is a positive signal: no ladder, no stuck count, no level change.
    assert profile.ladder_step is LadderStep.NONE
    assert profile.stuck_count == 0
    assert turn.level == start.level


def test_partial_success_guidance_disappears_after_the_next_turn() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()
    profile.on_utterance(
        Utterance("这是苹果。", confidence=0.9, start=1.0, end=2.0)
    )
    assert "answered in Chinese" in profile.on_turn_end().system_prompt

    profile.on_utterance(
        Utterance("I see a cat.", confidence=0.9, start=3.0, end=4.0)
    )
    following = profile.on_turn_end()

    # The one-shot hint disappears; the prompt itself may move from warm-up to
    # the bridge stage.
    assert "answered in Chinese" not in following.system_prompt


def test_away_grace_defaults_and_environment_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = SessionLifecycleConfig()
    assert defaults.away_silence_seconds == 90.0
    assert defaults.away_grace_seconds == 30.0

    monkeypatch.setenv("CC_AWAY_GRACE_SECONDS", "12.5")
    assert SessionLifecycleConfig.from_env().away_grace_seconds == 12.5


def test_session_cap_returns_a_goodbye_instruction_without_changing_level() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    goodbye = profile.on_session_cap()

    assert goodbye.end_session is True
    assert "bye" in goodbye.proactive_text.casefold()
    assert goodbye.level == start.level
    assert goodbye.system_prompt == start.system_prompt
    assert goodbye.voice == start.voice
    card = profile.get_constraint_card(start.level)
    assert len(goodbye.proactive_text.split()) <= card.max_sentence_length


def test_session_cap_warning_is_a_wrap_up_that_does_not_end() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    start = profile.on_session_start()

    warning = profile.on_session_cap_warning()

    assert warning is not None
    assert warning.end_session is False
    assert warning.proactive_text
    assert "bye" not in warning.proactive_text.casefold()
    assert warning.level == start.level
    assert warning.system_prompt == start.system_prompt
    assert warning.voice == start.voice
    assert profile.session_ended is False
    card = profile.get_constraint_card(start.level)
    assert len(warning.proactive_text.split()) <= card.max_sentence_length
