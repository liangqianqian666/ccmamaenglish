"""The three-level scaffolding ladder, driven through the AgentProfile seam.

Every test replays synthetic gateway events through ``FakeGatewayEventSource``:
no audio, no network. The ladder consumes the same turn/silence signals the
classifier produces and must never touch the level layer (level, patterns,
vocabulary, voice speed) or the AgentProfile protocol.
"""

from __future__ import annotations

import pytest

from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.scaffolding import LadderStep
from ccmamaenglish.profiles.child_english.signal_classifier import TurnSignal
from tests.support.event_source import FakeGatewayEventSource

_ENV_VARS = (
    "CC_CHILD_AGE",
    "CC_INITIAL_LEVEL_OVERRIDE",
    "CC_FLUENT_UPGRADE_STREAK",
    "CC_STUCK_SILENCE_STREAK",
    "CC_LONG_SILENCE_SECONDS",
    "CC_LOW_CONFIDENCE_THRESHOLD",
)

HELP = "我不知道。"
PARTIAL = "这是苹果。"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _source(
    **kwargs: object,
) -> tuple[ChildEnglishProfile, FakeGatewayEventSource]:
    kwargs.setdefault("initial_level_override", 2)
    profile = ChildEnglishProfile(**kwargs)  # type: ignore[arg-type]
    return profile, FakeGatewayEventSource(profile)


def test_a_single_stuck_turn_fires_the_first_immersion_hint() -> None:
    profile, source = _source()
    start = source.session_start()

    turn = source.speak(HELP, confidence=0.9, start=1.0, end=2.0)

    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    assert profile.scaffold_count == 1
    assert turn.mode == "immersion"
    assert turn.system_prompt.startswith(start.system_prompt)
    assert "Scaffolding step 1" in turn.system_prompt
    assert turn.level == start.level
    assert turn.voice == start.voice


def test_consecutive_stuck_turns_advance_through_all_three_levels() -> None:
    profile, source = _source()
    source.session_start()

    first = source.speak(HELP, confidence=0.9, start=1.0, end=2.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    assert profile.scaffold_count == 1
    assert first.mode == "immersion"
    assert "Scaffolding step 1" in first.system_prompt

    second = source.speak(HELP, confidence=0.9, start=3.0, end=4.0)
    assert profile.ladder_step is LadderStep.SCAFFOLD
    assert profile.scaffold_count == 2
    assert second.mode == "scaffolding"
    assert "Scaffolding step 2" in second.system_prompt
    assert "Chinese backing phrase" in second.system_prompt

    third = source.speak(HELP, confidence=0.9, start=5.0, end=6.0)
    assert profile.ladder_step is LadderStep.RESET_TOPIC
    assert profile.scaffold_count == 3
    assert third.mode == "immersion"
    assert "Scaffolding step 3" in third.system_prompt


def test_step_three_resets_the_topic_without_lowering_any_level_knob() -> None:
    profile, source = _source(initial_level_override=3)
    start = source.session_start()
    card = profile.get_constraint_card(start.level)
    source.speak(HELP, confidence=0.9, start=1.0, end=2.0)
    second = source.speak(HELP, confidence=0.9, start=3.0, end=4.0)

    third = source.speak(HELP, confidence=0.9, start=5.0, end=6.0)

    # A new activity, not a lower rung of language difficulty.
    assert second.topic_hint == start.topic_hint
    assert third.topic_hint != second.topic_hint
    assert third.level == start.level == 3
    assert third.voice == start.voice
    # The conversation stage may have moved on (warm-up -> conversation), but
    # the level layer itself is untouched.
    assert profile.get_constraint_card(third.level) == card
    assert "Scaffolding step 3" in third.system_prompt
    assert "Follow the child's lead" in third.system_prompt


def test_step_three_reset_overrides_a_child_topic_with_a_fresh_seed() -> None:
    profile, source = _source()
    source.session_start()
    source.speak("I like dinosaurs.", confidence=0.9, start=1.0, end=2.0)

    source.speak(HELP, confidence=0.9, start=3.0, end=4.0)
    source.speak(HELP, confidence=0.9, start=5.0, end=6.0)
    third = source.speak(HELP, confidence=0.9, start=7.0, end=8.0)

    assert profile.ladder_step is LadderStep.RESET_TOPIC
    assert third.topic_hint != "dinosaurs"
    assert third.topic_hint != ""


def test_repeated_stuck_turns_stay_at_step_three_but_count_every_firing() -> None:
    profile, source = _source()
    source.session_start()

    turns = [
        source.speak(HELP, confidence=0.9, start=1.0 + index * 2, end=2.0 + index * 2)
        for index in range(5)
    ]

    assert profile.ladder_step is LadderStep.RESET_TOPIC
    assert profile.scaffold_count == 5
    assert all("Scaffolding step 3" in turn.system_prompt for turn in turns[2:])
    assert all(
        earlier.topic_hint != later.topic_hint
        for earlier, later in zip(turns[2:], turns[3:])
    )


@pytest.mark.parametrize("duration", [1.0, 3.0])
def test_a_pending_silence_does_not_advance_the_ladder(duration: float) -> None:
    profile, source = _source()
    start = source.session_start()

    source.silence(duration)
    instruction = profile.on_turn_end()

    assert profile.last_signal is TurnSignal.PENDING
    assert profile.ladder_step is LadderStep.NONE
    assert profile.scaffold_count == 0
    assert "Scaffolding step" not in instruction.system_prompt
    assert instruction.system_prompt == start.system_prompt


def test_consecutive_long_silences_advance_only_once_stuck() -> None:
    profile, source = _source()
    start = source.session_start()

    source.silence(3.0)
    after_first = profile.on_turn_end()
    assert profile.ladder_step is LadderStep.NONE
    assert profile.scaffold_count == 0
    assert after_first.system_prompt == start.system_prompt

    source.silence(3.0)
    after_second = profile.on_turn_end()
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    assert profile.scaffold_count == 1
    assert "Scaffolding step 1" in after_second.system_prompt


def test_a_pending_silence_does_not_break_a_stuck_run() -> None:
    profile, source = _source()
    start = source.session_start()
    source.speak(HELP, confidence=0.9, start=1.0, end=2.0)

    source.silence(1.0)
    paused = profile.on_turn_end()
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    # The pause neither repeats the hint nor advances the rung.
    assert paused.system_prompt == start.system_prompt

    second = source.speak(HELP, confidence=0.9, start=3.0, end=4.0)
    assert profile.ladder_step is LadderStep.SCAFFOLD
    assert "Scaffolding step 2" in second.system_prompt


def test_a_fluent_answer_resets_to_step_one_with_a_different_hint() -> None:
    profile, source = _source()
    start = source.session_start()

    first = source.speak(HELP, confidence=0.9, start=1.0, end=2.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT

    fluent = source.speak("I see a cat.", confidence=0.9, start=3.0, end=4.0)
    assert profile.last_signal is TurnSignal.FLUENT
    assert profile.ladder_step is LadderStep.NONE
    assert profile.scaffold_count == 1
    assert "Scaffolding step" not in fluent.system_prompt
    assert fluent.guard_mode == "off"

    second = source.speak(HELP, confidence=0.9, start=5.0, end=6.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    assert profile.scaffold_count == 2
    assert "Scaffolding step 1" in second.system_prompt
    assert second.system_prompt != first.system_prompt


def test_a_fluent_answer_after_scaffolding_restarts_the_ladder() -> None:
    profile, source = _source()
    source.session_start()
    source.speak(HELP, confidence=0.9, start=1.0, end=2.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    source.speak(HELP, confidence=0.9, start=3.0, end=4.0)
    assert profile.ladder_step is LadderStep.SCAFFOLD

    source.speak("I see a cat.", confidence=0.9, start=5.0, end=6.0)
    assert profile.ladder_step is LadderStep.NONE

    turn = source.speak(HELP, confidence=0.9, start=7.0, end=8.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    assert "Scaffolding step 1" in turn.system_prompt


def test_low_confidence_stuck_advances_like_a_help_request() -> None:
    profile, source = _source()
    source.session_start()

    source.speak("I see a tree.", confidence=0.2, start=1.0, end=2.0)
    assert profile.last_signal is TurnSignal.STUCK
    assert profile.ladder_step is LadderStep.IMMERSION_HINT

    second = source.speak("I see a tree.", confidence=0.2, start=3.0, end=4.0)
    assert profile.ladder_step is LadderStep.SCAFFOLD
    assert "Scaffolding step 2" in second.system_prompt


def test_partial_success_is_positive_and_never_escalates() -> None:
    """Documented choice: a Chinese answer shows understanding, so it breaks the
    stuck run and fires no intervention (like a fluent reset), while only a
    fluent answer drives the level auto-upgrade.

    The next instruction carries one-shot English elicitation guidance (ADR
    §2.2 / user story 16); that is an appended hint, not a ladder step.
    """
    profile, source = _source()
    start = source.session_start()
    first = source.speak(HELP, confidence=0.9, start=1.0, end=2.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT

    partial = source.speak(PARTIAL, confidence=0.9, start=3.0, end=4.0)

    assert profile.last_signal is TurnSignal.PARTIAL_SUCCESS
    assert profile.ladder_step is LadderStep.NONE
    assert profile.scaffold_count == 1
    assert "Scaffolding step" not in partial.system_prompt
    assert "answered in Chinese" in partial.system_prompt

    second = source.speak(HELP, confidence=0.9, start=5.0, end=6.0)
    assert profile.ladder_step is LadderStep.IMMERSION_HINT
    assert profile.scaffold_count == 2
    assert "Scaffolding step 1" in second.system_prompt
    assert second.system_prompt != first.system_prompt
