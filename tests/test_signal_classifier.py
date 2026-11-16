"""Signal classification and auto-upgrade, driven through the AgentProfile seam.

Every test replays synthetic gateway events through ``FakeGatewayEventSource``:
no audio, no network. The classifier consumes only transcript, confidence and
timestamps.
"""

from __future__ import annotations

import pytest

from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.signal_classifier import (
    LevelChangeEvent,
    SignalConfig,
    TurnSignal,
)
from tests.support.event_source import FakeGatewayEventSource

_ENV_VARS = (
    "CC_CHILD_AGE",
    "CC_INITIAL_LEVEL_OVERRIDE",
    "CC_FLUENT_UPGRADE_STREAK",
    "CC_STUCK_SILENCE_STREAK",
    "CC_LONG_SILENCE_SECONDS",
    "CC_LOW_CONFIDENCE_THRESHOLD",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _source(
    **kwargs: object,
) -> tuple[ChildEnglishProfile, FakeGatewayEventSource]:
    kwargs.setdefault("initial_level_override", 1)
    profile = ChildEnglishProfile(**kwargs)  # type: ignore[arg-type]
    return profile, FakeGatewayEventSource(profile)


@pytest.mark.parametrize(
    ("transcript", "confidence", "expected"),
    [
        ("I see a cat.", 0.9, TurnSignal.FLUENT),
        ("这是苹果。", 0.9, TurnSignal.PARTIAL_SUCCESS),
        ("我不知道。", 0.9, TurnSignal.HELP),
        ("I see a cat.", 0.59, TurnSignal.STUCK),
    ],
)
def test_every_utterance_signal_is_classified(
    transcript: str,
    confidence: float,
    expected: TurnSignal,
) -> None:
    profile, source = _source()

    source.speak(transcript, confidence=confidence, start=1.0, end=2.0)

    assert profile.last_signal is expected
    assert profile.turns[-1].signal is expected


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        # Fluent Chinese: no request for help, so it is a partial success.
        ("这是苹果。", TurnSignal.PARTIAL_SUCCESS),
        ("我喜欢猫。", TurnSignal.PARTIAL_SUCCESS),
        ("我有一只小狗。", TurnSignal.PARTIAL_SUCCESS),
        ("我知道这是什么。", TurnSignal.PARTIAL_SUCCESS),
        ("我会说英语。", TurnSignal.PARTIAL_SUCCESS),
        ("今天是星期一。", TurnSignal.PARTIAL_SUCCESS),
        # Chinese help requests: each of the documented phrases is stuck.
        ("我不知道。", TurnSignal.HELP),
        ("这个我不知道。", TurnSignal.HELP),
        ("这个单词我不会。", TurnSignal.HELP),
        ("你能帮我吗？", TurnSignal.HELP),
        ("这个用英语怎么说？", TurnSignal.HELP),
        ("这是什么意思？", TurnSignal.HELP),
        ("我不懂。", TurnSignal.HELP),
        ("请教教我。", TurnSignal.HELP),
        # Help wins over the English part in mixed speech.
        ("I don't know，我不知道。", TurnSignal.HELP),
    ],
)
def test_chinese_fluent_and_chinese_help_are_distinguished(
    transcript: str, expected: TurnSignal
) -> None:
    _, source = _source()

    source.speak(transcript, confidence=0.9, start=1.0, end=2.0)

    assert source.profile.last_signal is expected  # type: ignore[attr-defined]


def test_missing_confidence_is_not_treated_as_low() -> None:
    profile, source = _source()

    source.speak("I see a cat.", confidence=None, start=1.0, end=2.0)

    assert profile.last_signal is TurnSignal.FLUENT


@pytest.mark.parametrize(
    "transcript",
    ["um", "uh", "hmm", "ah", "oh", "um uh", "Hmm...", "  "],
)
def test_filler_only_english_is_pending_not_fluent(transcript: str) -> None:
    profile, source = _source()

    source.speak(transcript, confidence=0.95, start=1.0, end=2.0)

    assert profile.last_signal is TurnSignal.PENDING
    assert profile.turns[-1].signal is TurnSignal.PENDING


def test_confidence_exactly_at_the_threshold_is_not_low() -> None:
    profile, source = _source()

    source.speak("I see a cat.", confidence=0.6, start=1.0, end=2.0)

    assert profile.last_signal is TurnSignal.FLUENT


def test_low_confidence_only_overrides_english_turns() -> None:
    profile, source = _source()

    source.speak("这是苹果。", confidence=0.1, start=1.0, end=2.0)

    assert profile.last_signal is TurnSignal.PARTIAL_SUCCESS


def test_single_short_silence_is_pending() -> None:
    profile, source = _source()

    source.silence(1.0)

    assert profile.last_signal is TurnSignal.PENDING


def test_single_long_silence_is_still_pending() -> None:
    profile, source = _source()

    source.silence(3.0)

    assert profile.last_signal is TurnSignal.PENDING


def test_consecutive_long_silences_become_stuck() -> None:
    profile, source = _source()

    source.silence(3.0)
    source.silence(3.0)

    assert [record.signal for record in profile.silences] == [
        TurnSignal.PENDING,
        TurnSignal.STUCK,
    ]
    assert profile.last_signal is TurnSignal.STUCK
    assert profile.stuck_count == 1


def test_a_short_silence_breaks_the_long_silence_streak() -> None:
    profile, source = _source()

    source.silence(3.0)
    source.silence(1.0)
    source.silence(3.0)

    assert profile.last_signal is TurnSignal.PENDING
    assert profile.stuck_count == 0


def test_a_normal_utterance_resets_the_silence_streak() -> None:
    profile, source = _source()

    source.silence(3.0)
    source.speak("I see a cat.", confidence=0.9, start=1.0, end=2.0)
    source.silence(3.0)

    assert profile.last_signal is TurnSignal.PENDING
    assert profile.stuck_count == 0


def _speak_fluent(
    source: FakeGatewayEventSource, start: float, end: float
) -> int:
    return source.speak(
        "I see a cat.", confidence=0.9, start=start, end=end
    ).level


def test_two_consecutive_fluent_turns_upgrade_one_level_and_record_an_event() -> None:
    profile, source = _source(initial_level_override=1)
    source.session_start()

    first_level = _speak_fluent(source, start=1.0, end=2.0)
    second_level = _speak_fluent(source, start=3.0, end=4.0)

    assert first_level == 1
    assert second_level == 2
    assert profile.level == 2
    assert profile.level_changes == (
        LevelChangeEvent(at=4.0, from_level=1, to_level=2),
    )
    assert profile.level_changes[0].reason == "auto_upgrade"
    assert profile.level_changes[0].as_dict() == {
        "at": 4.0,
        "from": 1,
        "to": 2,
        "reason": "auto_upgrade",
    }


def test_one_fluent_turn_does_not_upgrade() -> None:
    profile, source = _source(initial_level_override=1)

    level = _speak_fluent(source, start=1.0, end=2.0)

    assert level == 1
    assert profile.level_changes == ()


def test_each_upgrade_needs_a_fresh_run_of_fluent_turns() -> None:
    profile, source = _source(initial_level_override=1)

    levels = [
        _speak_fluent(source, start=start, end=start + 1.0)
        for start in (1.0, 3.0, 5.0, 7.0)
    ]

    assert levels == [1, 2, 2, 3]
    assert [
        (event.from_level, event.to_level) for event in profile.level_changes
    ] == [(1, 2), (2, 3)]


@pytest.mark.parametrize(
    ("transcript", "confidence"),
    [
        ("这是苹果。", 0.9),
        ("我不知道。", 0.9),
        ("I see a cat.", 0.4),
    ],
)
def test_non_fluent_turns_reset_the_fluent_streak(
    transcript: str, confidence: float
) -> None:
    profile, source = _source(initial_level_override=1)

    _speak_fluent(source, start=1.0, end=2.0)
    source.speak(transcript, confidence=confidence, start=3.0, end=4.0)
    _speak_fluent(source, start=5.0, end=6.0)
    assert profile.level == 1

    _speak_fluent(source, start=7.0, end=8.0)

    assert profile.level == 2


def test_silence_resets_the_fluent_streak() -> None:
    profile, source = _source(initial_level_override=1)

    _speak_fluent(source, start=1.0, end=2.0)
    source.silence(3.0)
    _speak_fluent(source, start=3.0, end=4.0)
    assert profile.level == 1

    _speak_fluent(source, start=5.0, end=6.0)

    assert profile.level == 2


def test_upgrades_cap_at_level_five_without_a_no_op_event() -> None:
    profile, source = _source(initial_level_override=5)

    _speak_fluent(source, start=1.0, end=2.0)
    level = _speak_fluent(source, start=3.0, end=4.0)

    assert level == 5
    assert profile.level == 5
    assert profile.level_changes == ()


def test_four_fluent_turns_from_level_four_reach_level_five_and_stop() -> None:
    profile, source = _source(initial_level_override=4)

    levels = [
        _speak_fluent(source, start=start, end=start + 1.0)
        for start in (1.0, 3.0, 5.0, 7.0)
    ]

    assert levels == [4, 5, 5, 5]
    assert [
        (event.from_level, event.to_level) for event in profile.level_changes
    ] == [(4, 5)]


def test_no_stuck_signal_ever_downgrades_the_level() -> None:
    profile, source = _source(initial_level_override=2)

    # Two fluent turns first upgrade L2 -> L3.
    _speak_fluent(source, start=1.0, end=2.0)
    _speak_fluent(source, start=3.0, end=4.0)
    assert profile.level == 3

    # Then every negative signal the classifier knows about.
    source.speak("我不知道。", confidence=0.9, start=5.0, end=6.0)
    source.speak("我喜欢苹果。", confidence=0.9, start=7.0, end=8.0)
    source.speak("I see a cat.", confidence=0.2, start=9.0, end=10.0)
    source.silence(3.0)
    source.silence(3.0)
    source.silence(30.0)

    assert profile.level == 3
    assert all(
        event.to_level > event.from_level for event in profile.level_changes
    )


def test_stuck_count_counts_help_and_stuck_turns_but_not_partial_success() -> None:
    profile, source = _source()

    source.speak("我不知道。", confidence=0.9, start=1.0, end=2.0)
    source.speak("这是苹果。", confidence=0.9, start=3.0, end=4.0)
    source.speak("I see a cat.", confidence=0.2, start=5.0, end=6.0)
    source.silence(3.0)
    source.silence(3.0)

    assert profile.stuck_count == 3


def test_fluent_upgrade_streak_is_configurable() -> None:
    profile, source = _source(
        initial_level_override=1,
        signal_config=SignalConfig(consecutive_fluent_for_upgrade=3),
    )

    levels = [
        _speak_fluent(source, start=start, end=start + 1.0)
        for start in (1.0, 3.0, 5.0)
    ]

    assert levels == [1, 1, 2]
    assert profile.level == 2


def test_long_silence_threshold_is_configurable() -> None:
    profile, source = _source(
        signal_config=SignalConfig(long_silence_seconds=1.0)
    )

    source.silence(1.0)
    source.silence(1.0)

    assert [record.signal for record in profile.silences] == [
        TurnSignal.PENDING,
        TurnSignal.STUCK,
    ]


def test_stuck_silence_streak_is_configurable() -> None:
    profile, source = _source(
        signal_config=SignalConfig(consecutive_silences_for_stuck=3)
    )

    source.silence(3.0)
    source.silence(3.0)
    assert profile.last_signal is TurnSignal.PENDING

    source.silence(3.0)
    assert profile.last_signal is TurnSignal.STUCK


def test_low_confidence_threshold_is_configurable() -> None:
    profile, source = _source(
        signal_config=SignalConfig(low_confidence_threshold=0.4)
    )

    source.speak("I see a cat.", confidence=0.5, start=1.0, end=2.0)
    assert profile.last_signal is TurnSignal.FLUENT

    source.speak("I see a cat.", confidence=0.3, start=3.0, end=4.0)
    assert profile.last_signal is TurnSignal.STUCK


def test_help_phrases_are_configurable() -> None:
    profile, source = _source(
        signal_config=SignalConfig(help_phrases=("救命", "怎么读"))
    )

    source.speak("救命！", confidence=0.9, start=1.0, end=2.0)
    assert profile.last_signal is TurnSignal.HELP

    source.speak("我不知道。", confidence=0.9, start=3.0, end=4.0)
    assert profile.last_signal is TurnSignal.PARTIAL_SUCCESS


def test_signal_thresholds_can_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_FLUENT_UPGRADE_STREAK", "3")
    monkeypatch.setenv("CC_STUCK_SILENCE_STREAK", "3")
    monkeypatch.setenv("CC_LONG_SILENCE_SECONDS", "1.0")
    monkeypatch.setenv("CC_LOW_CONFIDENCE_THRESHOLD", "0.4")
    profile, source = _source(initial_level_override=1)

    levels = [
        _speak_fluent(source, start=start, end=start + 1.0)
        for start in (1.0, 3.0)
    ]
    assert levels == [1, 1]

    source.speak("I see a cat.", confidence=0.5, start=5.0, end=6.0)
    assert profile.last_signal is TurnSignal.FLUENT
    assert profile.level == 2

    source.silence(1.0)
    source.silence(1.0)
    assert profile.last_signal is TurnSignal.PENDING
    source.silence(1.0)
    assert profile.last_signal is TurnSignal.STUCK


def test_explicit_config_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_FLUENT_UPGRADE_STREAK", "5")
    profile, source = _source(
        initial_level_override=1,
        signal_config=SignalConfig(consecutive_fluent_for_upgrade=2),
    )

    levels = [
        _speak_fluent(source, start=start, end=start + 1.0)
        for start in (1.0, 3.0)
    ]

    assert levels == [1, 2]
    assert profile.level == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CC_FLUENT_UPGRADE_STREAK", "two"),
        ("CC_STUCK_SILENCE_STREAK", "many"),
        ("CC_LONG_SILENCE_SECONDS", "soon"),
        ("CC_LOW_CONFIDENCE_THRESHOLD", "high"),
    ],
)
def test_non_numeric_environment_thresholds_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        _source()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"consecutive_fluent_for_upgrade": 0},
        {"consecutive_silences_for_stuck": 1},
        {"long_silence_seconds": 0},
        {"low_confidence_threshold": 0},
        {"low_confidence_threshold": 1.5},
        {"help_phrases": ()},
        {"help_phrases": ("",)},
    ],
)
def test_invalid_signal_config_is_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        SignalConfig(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"consecutive_fluent_for_upgrade": "2"},
        {"consecutive_silences_for_stuck": "2"},
        {"long_silence_seconds": True},
        {"low_confidence_threshold": True},
    ],
)
def test_mistyped_signal_config_is_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(TypeError):
        SignalConfig(**kwargs)  # type: ignore[arg-type]


def test_turn_history_is_ordered_and_keeps_the_transcript() -> None:
    profile, source = _source()

    source.speak("I see a cat.", confidence=0.9, start=1.0, end=2.0)
    source.speak("我喜欢猫。", confidence=0.9, start=3.0, end=4.0)

    assert [turn.seq for turn in profile.turns] == [1, 2]
    assert [turn.transcript for turn in profile.turns] == [
        "I see a cat.",
        "我喜欢猫。",
    ]
    assert [turn.signal for turn in profile.turns] == [
        TurnSignal.FLUENT,
        TurnSignal.PARTIAL_SUCCESS,
    ]
