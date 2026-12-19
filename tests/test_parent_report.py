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

from ccmamaenglish.profiles.base import (
    AgentProfile,
    InteractionQualityAware,
    Utterance,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.report import persist_parent_report
from ccmamaenglish.profiles.stub import StubProfile

_ENV_VARS = (
    "CC_CHILD_AGE",
    "CC_INITIAL_LEVEL_OVERRIDE",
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
    # Fluent turns no longer auto-upgrade (ADR-0004): the parent raises the
    # level by hand from the Parent Panel.
    profile.on_parent_level_adjust(1)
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
    }
    assert session["session_id"] == "session-123"
    assert session["child_id"] == "child-9"
    assert datetime.fromisoformat(session["started_at"]).timestamp() == SESSION_START
    assert datetime.fromisoformat(session["ended_at"]).timestamp() == SESSION_END
    assert session["duration_seconds"] == 300
    assert session["initial_level"] == 2
    assert session["final_level"] == 3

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
        "false_interruption_count",
        "barge_in_count",
        "avg_barge_in_response_ms",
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
    assert event["reason"] == "parent_adjust"
    assert datetime.fromisoformat(event["at"]).timestamp() == SESSION_END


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
    assert [turn["ai_level"] for turn in turns] == [2, 2, 3, 3, 3]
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


def test_report_has_no_post_hoc_downgrade_fields() -> None:
    profile = _drive_report_session()

    report = profile.build_parent_report()

    assert "parent_action" not in report
    assert "suggested_action" not in report["session"]
    assert "suggested_level" not in report["session"]
    assert not hasattr(profile, "apply_parent_decision")


def test_state_round_trip_continues_the_same_session() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=1,
        clock=FixedClock(SESSION_START, SESSION_END),
        session_id="round-trip",
        child_id="child-7",
    )
    profile.on_session_start()
    _speak(profile, "I like dinosaurs.", start=1.0, end=2.0, ai_text="Dinosaurs!")
    profile.record_response_latency(321.0)
    # A manual level change must survive the snapshot round-trip (ADR-0004).
    profile.on_parent_level_adjust(1)

    data = json.loads(json.dumps(profile.dump_state()))
    restored = ChildEnglishProfile.load_state(data, clock=FixedClock(SESSION_END))

    assert isinstance(restored, AgentProfile)
    assert restored.session_id == profile.session_id == "round-trip"
    assert restored.child_id == profile.child_id == "child-7"
    assert restored.level == profile.level == 2
    assert restored.turns == profile.turns
    assert restored.silences == profile.silences
    assert restored.level_changes == profile.level_changes
    assert restored.session_started_at == SESSION_START
    assert restored.ladder_step == profile.ladder_step
    assert restored.scaffold_count == profile.scaffold_count
    assert restored.on_turn_end().topic_hint == "dinosaurs"

    # Continue: fluent turns no longer change the level.
    _speak(restored, "I see a cat.", start=3.0, end=4.0)

    assert restored.level == 2
    report = restored.build_parent_report()
    assert report["metrics"]["avg_response_latency_ms"] == 321
    assert report["turns"][0]["ai_text"] == "Dinosaurs!"
    assert report["level_change_events"][0]["reason"] == "parent_adjust"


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


def test_barge_in_naturalness_metrics_default_to_zero() -> None:
    profile = ChildEnglishProfile(clock=FixedClock(SESSION_START, SESSION_END))
    profile.on_session_start()

    metrics = profile.build_parent_report()["metrics"]
    assert metrics["false_interruption_count"] == 0
    assert metrics["barge_in_count"] == 0
    assert metrics["avg_barge_in_response_ms"] == 0


def test_barge_in_naturalness_metrics_are_reported_and_round_trip() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2,
        clock=FixedClock(SESSION_START, SESSION_END),
    )
    profile.on_session_start()
    assert isinstance(profile, InteractionQualityAware)

    profile.on_barge_in()
    profile.on_barge_in()
    profile.record_barge_in_response(180.0)
    profile.record_barge_in_response(220.0)
    profile.on_false_interruption()
    profile.on_false_interruption()
    profile.on_false_interruption()

    restored = ChildEnglishProfile.load_state(
        json.loads(json.dumps(profile.dump_state())),
        clock=FixedClock(SESSION_END),
    )
    metrics = restored.build_parent_report()["metrics"]
    assert metrics["false_interruption_count"] == 3
    assert metrics["barge_in_count"] == 2
    assert metrics["avg_barge_in_response_ms"] == 200


@pytest.mark.parametrize("value", [-1.0, float("nan"), float("inf")])
def test_invalid_barge_in_response_is_rejected(value: float) -> None:
    profile = ChildEnglishProfile(clock=FixedClock(SESSION_START, SESSION_END))

    with pytest.raises(ValueError):
        profile.record_barge_in_response(value)


def test_bool_barge_in_response_is_rejected() -> None:
    profile = ChildEnglishProfile(clock=FixedClock(SESSION_START, SESSION_END))

    with pytest.raises(TypeError):
        profile.record_barge_in_response(True)  # type: ignore[arg-type]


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
