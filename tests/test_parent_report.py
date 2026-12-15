"""Parent report: the JSON session snapshot and the profile state round-trip.

Everything is driven through the ``AgentProfile`` seam with an injected clock:
no audio, no network, no real waiting. The report is the single data source the
parent backend maps onto its UI.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest

from ccmamaenglish.profiles.base import AgentProfile, Utterance
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.report import (
    ReportConfig,
    persist_parent_report,
)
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
    "CC_REPORT_DIR",
    "CC_REPORT_PATH",
)

SESSION_START = 1_700_000_000.0
SESSION_END = 1_700_000_300.0


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class FixedClock:
    """A clock that returns queued times, repeating the last one."""

    def __init__(self, *times: float) -> None:
        self._times = list(times)

    def __call__(self) -> float:
        if len(self._times) > 1:
            return self._times.pop(0)
        return self._times[0]


def _speak(
    profile: ChildEnglishProfile,
    transcript: str,
    *,
    confidence: float | None = 0.9,
    start: float,
    end: float,
    ai_text: str | None = None,
) -> None:
    profile.on_utterance(
        Utterance(
            transcript=transcript,
            confidence=confidence,
            start=start,
            end=end,
        )
    )
    profile.on_turn_end()
    if ai_text is not None:
        profile.on_assistant_utterance(ai_text)


def _drive_report_session() -> ChildEnglishProfile:
    profile = ChildEnglishProfile(
        initial_level_override=2,
        clock=FixedClock(SESSION_START, SESSION_END),
        session_id="session-123",
        child_id="child-9",
    )
    profile.on_session_start()
    # A greeting before any child turn is not a turn reply and must be ignored.
    profile.on_assistant_utterance("Hi! Let's play.")

    _speak(
        profile,
        "I see a cat.",
        start=1.0,
        end=2.0,
        ai_text="I see a cat.",
    )
    _speak(
        profile,
        "I like to run.",
        start=3.0,
        end=4.0,
        ai_text="You like to run.",
    )
    _speak(profile, "我不知道。", start=5.0, end=6.0, ai_text="Try again.")
    _speak(profile, "", confidence=None, start=7.0, end=8.0)
    _speak(profile, "banana", start=9.0, end=10.0, ai_text="Banana!")

    # Observed gaps are the only silence totals; timer checkpoints are
    # proactive-only and must never be summed here.
    profile.observe_silence(3.0)
    profile.observe_silence(3.0)
    profile.observe_silence(1.5)
    profile.record_response_latency(400.0)
    profile.record_response_latency(600.0)
    return profile


def test_parent_report_has_the_full_part_a_shape_and_metrics() -> None:
    profile = _drive_report_session()

    report = profile.build_parent_report()

    assert set(report) == {
        "session",
        "metrics",
        "level_change_events",
        "turns",
        "parent_action",
    }
    session = report["session"]
    assert set(session) == {
        "session_id",
        "child_id",
        "started_at",
        "ended_at",
        "duration_seconds",
        "initial_level",
        "final_level",
        "suggested_action",
        "suggested_level",
    }
    assert session["session_id"] == "session-123"
    assert session["child_id"] == "child-9"
    assert datetime.fromisoformat(session["started_at"]).timestamp() == SESSION_START
    assert datetime.fromisoformat(session["ended_at"]).timestamp() == SESSION_END
    assert session["duration_seconds"] == 300
    assert session["initial_level"] == 2
    assert session["final_level"] == 3
    assert session["suggested_action"] == "keep"
    assert session["suggested_level"] is None

    metrics = report["metrics"]
    assert set(metrics) == {
        "total_turns",
        "fluent_count",
        "chinese_fluent_count",
        "help_request_count",
        "stuck_count",
        "scaffold_count",
        "avg_response_latency_ms",
        "silence_total_ms",
        "vocab_unique",
        "vocab_target_hit",
        "level_change_events",
    }
    assert metrics["total_turns"] == 5
    assert metrics["fluent_count"] == 3
    assert metrics["chinese_fluent_count"] == 0
    assert metrics["help_request_count"] == 1
    assert metrics["stuck_count"] == 2
    assert metrics["scaffold_count"] == 2
    assert metrics["avg_response_latency_ms"] == 500
    assert metrics["silence_total_ms"] == 7500
    assert metrics["level_change_events"] == report["level_change_events"]

    assert isinstance(report["level_change_events"], list)
    assert len(report["level_change_events"]) == 1
    event = report["level_change_events"][0]
    assert set(event) == {"at", "from", "to", "reason"}
    assert event["from"] == 2 and event["to"] == 3
    assert event["reason"] == "auto_upgrade"
    assert datetime.fromisoformat(event["at"]).timestamp() == 4.0

    parent = report["parent_action"]
    assert parent == {
        "suggested_action": "keep",
        "parent_decision": None,
        "applied_at": None,
    }


def test_turns_pair_assistant_text_map_pending_to_silence_and_highlight_stuck() -> None:
    profile = _drive_report_session()

    turns = profile.build_parent_report()["turns"]

    assert [turn["seq"] for turn in turns] == [1, 2, 3, 4, 5]
    assert [turn["child_text"] for turn in turns] == [
        "I see a cat.",
        "I like to run.",
        "我不知道。",
        "",
        "banana",
    ]
    assert [turn["child_signal"] for turn in turns] == [
        "fluent",
        "fluent",
        "help",
        "silence",
        "fluent",
    ]
    # The greeting was not paired with turn one.
    assert turns[0]["ai_text"] == "I see a cat."
    assert turns[1]["ai_text"] == "You like to run."
    assert turns[2]["ai_text"] == "Try again."
    assert turns[3]["ai_text"] == ""
    assert turns[4]["ai_text"] == "Banana!"
    assert all(turn["ai_mode"] in ("immersion", "scaffolding") for turn in turns)
    assert [turn["ai_level"] for turn in turns] == [2, 3, 3, 3, 3]
    assert [turn["is_stuck_highlight"] for turn in turns] == [
        False,
        False,
        True,
        False,
        False,
    ]


def test_only_the_first_assistant_reply_is_paired_with_its_child_turn() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=FixedClock(SESSION_START, SESSION_END)
    )
    profile.on_session_start()
    profile.on_utterance(
        Utterance("I see a cat.", confidence=0.9, start=1.0, end=2.0)
    )
    profile.on_turn_end()

    profile.on_assistant_utterance("First reply.")
    profile.on_assistant_utterance("An extra assistant message.")
    profile.on_assistant_utterance("A later proactive message.")

    turns = profile.build_parent_report()["turns"]
    assert turns[0]["ai_text"] == "First reply."
    # The full assistant log is still observable for debugging.
    assert profile.assistant_texts == (
        "First reply.",
        "An extra assistant message.",
        "A later proactive message.",
    )


def test_proactive_assistant_messages_before_any_turn_are_not_paired() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=FixedClock(SESSION_START, SESSION_END)
    )
    profile.on_session_start()
    profile.on_assistant_utterance("Hi! Let's play.")

    profile.on_utterance(
        Utterance("I see a cat.", confidence=0.9, start=1.0, end=2.0)
    )
    profile.on_turn_end()
    profile.on_assistant_utterance("A cat!")

    turns = profile.build_parent_report()["turns"]
    assert turns[0]["ai_text"] == "A cat!"


def test_a_second_stuck_turn_records_scaffolding_mode() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=FixedClock(SESSION_START, SESSION_END)
    )
    profile.on_session_start()

    _speak(profile, "我不知道。", start=1.0, end=2.0, ai_text="Hint one.")
    _speak(profile, "我不会。", start=3.0, end=4.0, ai_text="Model sentence.")

    turns = profile.build_parent_report()["turns"]

    assert [turn["ai_mode"] for turn in turns] == ["immersion", "scaffolding"]
    assert [turn["ai_level"] for turn in turns] == [2, 2]
    assert profile.scaffold_count == 2


def test_vocabulary_counts_unique_words_and_final_level_hits() -> None:
    profile = _drive_report_session()
    metrics = profile.build_parent_report()["metrics"]

    # i, see, a, cat, like, to, run, banana
    assert metrics["vocab_unique"] == 8
    # Only "run" is in the final (level 3) vocabulary pool.
    assert metrics["vocab_target_hit"] == 1


def _drive_turns(
    profile: ChildEnglishProfile, *, fluent: int, help_turns: int
) -> None:
    score = 0
    for index in range(fluent + help_turns):
        start = float(index * 2)
        if index < help_turns:
            _speak(profile, "我不知道。", start=start, end=start + 1.0)
        else:
            _speak(profile, "I see a cat.", start=start, end=start + 1.0)
        score += 1
    assert score == fluent + help_turns


def test_suggested_action_flips_at_the_threshold_and_is_configurable() -> None:
    at_threshold = ChildEnglishProfile(
        initial_level_override=2, clock=FixedClock(SESSION_START, SESSION_END)
    )
    at_threshold.on_session_start()
    _drive_turns(at_threshold, fluent=6, help_turns=4)
    session = at_threshold.build_parent_report()["session"]
    assert session["suggested_action"] == "suggest_downgrade"
    assert session["suggested_level"] == session["final_level"] - 1

    below = ChildEnglishProfile(
        initial_level_override=2, clock=FixedClock(SESSION_START, SESSION_END)
    )
    below.on_session_start()
    _drive_turns(below, fluent=7, help_turns=3)
    assert below.build_parent_report()["session"]["suggested_action"] == "keep"

    # The ratio is configurable: 3/10 crosses a 0.3 threshold.
    lowered_ratio = ChildEnglishProfile(
        initial_level_override=2,
        clock=FixedClock(SESSION_START, SESSION_END),
        report_config=ReportConfig(downgrade_stuck_ratio=0.3),
    )
    lowered_ratio.on_session_start()
    _drive_turns(lowered_ratio, fluent=7, help_turns=3)
    assert (
        lowered_ratio.build_parent_report()["session"]["suggested_action"]
        == "suggest_downgrade"
    )

    # The minimum turn count is configurable: ten turns no longer qualifies.
    higher_minimum = ChildEnglishProfile(
        initial_level_override=2,
        clock=FixedClock(SESSION_START, SESSION_END),
        report_config=ReportConfig(downgrade_min_turns=20),
    )
    higher_minimum.on_session_start()
    _drive_turns(higher_minimum, fluent=6, help_turns=4)
    assert (
        higher_minimum.build_parent_report()["session"]["suggested_action"] == "keep"
    )


def test_suggested_level_is_floored_at_level_one() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=1, clock=FixedClock(SESSION_START, SESSION_END)
    )
    profile.on_session_start()
    _drive_turns(profile, fluent=0, help_turns=10)

    session = profile.build_parent_report()["session"]

    assert session["final_level"] == 1
    assert session["suggested_action"] == "suggest_downgrade"
    assert session["suggested_level"] == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"downgrade_stuck_ratio": 0.0},
        {"downgrade_stuck_ratio": 1.1},
        {"downgrade_stuck_ratio": "high"},
        {"downgrade_min_turns": 0},
        {"downgrade_min_turns": True},
    ],
)
def test_invalid_report_config_is_rejected(kwargs: dict[str, Any]) -> None:
    with pytest.raises((TypeError, ValueError)):
        ReportConfig(**kwargs)


def test_report_is_json_serializable_and_contains_no_audio() -> None:
    profile = _drive_report_session()

    report = profile.build_parent_report()
    text = json.dumps(report)

    assert json.loads(text) == report

    def walk(value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                assert "audio" not in key.casefold()
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        else:
            assert not isinstance(value, (bytes, bytearray))

    walk(report)


def test_parent_keep_decision_records_the_timestamp_without_changing_level() -> None:
    profile = _drive_report_session()

    profile.apply_parent_decision("keep", at=SESSION_END + 5)
    report = profile.build_parent_report()

    parent = report["parent_action"]
    assert parent["suggested_action"] == "keep"
    assert parent["parent_decision"] == "keep"
    assert datetime.fromisoformat(parent["applied_at"]).timestamp() == SESSION_END + 5
    assert report["session"]["final_level"] == 3


def test_parent_downgrade_decision_lowers_one_level_and_records_the_event() -> None:
    profile = _drive_report_session()
    level_before = profile.level

    profile.apply_parent_decision("downgrade", at=SESSION_END + 10)
    report = profile.build_parent_report()

    assert profile.level == level_before - 1
    assert report["session"]["final_level"] == level_before - 1
    assert report["parent_action"]["parent_decision"] == "downgrade"
    event = report["level_change_events"][-1]
    assert event["from"] == level_before
    assert event["to"] == level_before - 1
    assert event["reason"] == "parent_downgrade"
    assert datetime.fromisoformat(event["at"]).timestamp() == SESSION_END + 10

    # A repeated downgrade call does not double-apply.
    profile.apply_parent_decision("downgrade", at=SESSION_END + 20)
    assert profile.level == level_before - 1


def test_parent_downgrade_at_level_one_is_floored_without_a_no_op_event() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=1, clock=FixedClock(SESSION_START, SESSION_END)
    )
    profile.on_session_start()

    profile.apply_parent_decision("downgrade", at=SESSION_END)
    report = profile.build_parent_report()

    assert report["session"]["final_level"] == 1
    assert report["parent_action"]["parent_decision"] == "downgrade"
    assert report["level_change_events"] == []


@pytest.mark.parametrize("decision", ["UPGRADE", "", "maybe"])
def test_unknown_parent_decision_is_rejected(decision: str) -> None:
    profile = ChildEnglishProfile(clock=FixedClock(SESSION_START))
    profile.on_session_start()

    with pytest.raises(ValueError):
        profile.apply_parent_decision(decision, at=SESSION_END)


def test_state_round_trip_continues_the_same_session() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=1,
        clock=FixedClock(SESSION_START, SESSION_END),
        session_id="round-trip",
        child_id="child-7",
    )
    profile.on_session_start()
    # One fluent turn leaves a fluent streak of one: after the round-trip the
    # next fluent turn must upgrade the level.
    _speak(profile, "I like dinosaurs.", start=1.0, end=2.0, ai_text="Dinosaurs!")
    profile.record_response_latency(321.0)
    profile.apply_parent_decision("keep", at=3.0)

    data = json.loads(json.dumps(profile.dump_state()))
    restored = ChildEnglishProfile.load_state(data, clock=FixedClock(SESSION_END))

    assert isinstance(restored, AgentProfile)
    assert restored.session_id == profile.session_id == "round-trip"
    assert restored.child_id == profile.child_id == "child-7"
    assert restored.level == profile.level == 1
    assert restored.turns == profile.turns
    assert restored.silences == profile.silences
    assert restored.level_changes == profile.level_changes
    assert restored.session_started_at == SESSION_START
    assert restored.ladder_step == profile.ladder_step
    assert restored.scaffold_count == profile.scaffold_count
    assert restored.on_turn_end().topic_hint == "dinosaurs"

    # Continue: the restored fluent streak makes this the second fluent turn.
    _speak(restored, "I see a cat.", start=3.0, end=4.0)

    assert restored.level == 2
    assert profile.level == 1
    report = restored.build_parent_report()
    assert report["metrics"]["avg_response_latency_ms"] == 321
    assert report["turns"][0]["ai_text"] == "Dinosaurs!"
    assert report["parent_action"]["parent_decision"] == "keep"


def test_dump_state_is_json_serializable_and_keeps_the_pending_ladder_step() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=FixedClock(SESSION_START)
    )
    profile.on_session_start()
    profile.on_utterance(
        Utterance("我不知道。", confidence=0.9, start=1.0, end=2.0)
    )

    data = profile.dump_state()
    text = json.dumps(data)
    restored = ChildEnglishProfile.load_state(json.loads(text))

    assert restored.ladder_step == profile.ladder_step
    assert restored.scaffold_count == profile.scaffold_count == 1
    assert restored.on_turn_end().mode == "immersion"


def test_seam_exposes_assistant_text_and_latency_notifications() -> None:
    stub = StubProfile()
    stub.on_assistant_utterance("Hi there!")
    stub.record_response_latency(250.0)

    assert stub.assistant_texts == ["Hi there!"]
    assert stub.response_latencies == [250.0]
    assert isinstance(stub, AgentProfile)

    profile = ChildEnglishProfile(clock=FixedClock(SESSION_START, SESSION_END))
    assert isinstance(profile, AgentProfile)
    profile.on_session_start()
    profile.record_response_latency(125.0)
    assert profile.build_parent_report()["metrics"]["avg_response_latency_ms"] == 125


def test_avg_latency_is_zero_when_no_samples_were_reported() -> None:
    profile = ChildEnglishProfile(clock=FixedClock(SESSION_START, SESSION_END))
    profile.on_session_start()

    assert profile.build_parent_report()["metrics"]["avg_response_latency_ms"] == 0


def test_persist_parent_report_is_log_only_without_configuration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    report = {"session": {"session_id": "abc"}}

    path = persist_parent_report(report)

    assert path is None
    assert list(tmp_path.iterdir()) == []


def test_persist_parent_report_honors_report_dir_and_report_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    report = {"session": {"session_id": "abc"}}

    monkeypatch.setenv("CC_REPORT_DIR", str(tmp_path / "dir"))
    path = persist_parent_report(report)
    assert path is not None
    written = tmp_path / "dir" / "parent-report-abc.json"
    assert written.exists()
    assert json.loads(written.read_text(encoding="utf-8")) == report

    explicit = tmp_path / "explicit.json"
    monkeypatch.setenv("CC_REPORT_PATH", str(explicit))
    path = persist_parent_report(report)
    assert path == str(explicit)
    assert json.loads(explicit.read_text(encoding="utf-8")) == report
