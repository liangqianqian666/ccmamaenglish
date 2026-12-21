"""Startup-chain telemetry and barge-in naturalness telemetry (ADR-0008).

Pure data tests: no audio, network, or LiveKit session. The wire format is
parsed from the cc-parent data channel and the collectors are driven directly.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from livekit.agents import llm
from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    AgentStateChangedEvent,
    UserStateChangedEvent,
)

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.gateway.parent_channel import (
    EXIT,
    LEVEL_ADJUST,
    TELEMETRY,
    ClientTelemetry,
    TelemetrySpan,
    parse_client_telemetry,
    parse_parent_command,
)
from ccmamaenglish.gateway.telemetry import (
    GatewayStartupTracker,
    InteractionQualityCollector,
    StartupChainCollector,
    WastedGenerationTracker,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from tests.support.fakes import FakeEngine, FixedClock, RecordingLogger


# --- wire protocol ---------------------------------------------------------


def test_parse_client_telemetry_reads_name_and_duration() -> None:
    payload = {
        "type": TELEMETRY,
        "spans": [
            {"name": "client.page_load", "duration_ms": 120.5},
            {"name": "client.tap_to_token", "duration_ms": 80},
        ],
    }

    telemetry = parse_client_telemetry(json.dumps(payload))

    assert telemetry == ClientTelemetry(
        spans=(
            TelemetrySpan(name="client.page_load", duration_ms=120.5),
            TelemetrySpan(name="client.tap_to_token", duration_ms=80.0),
        )
    )


def test_parse_client_telemetry_accepts_bytes() -> None:
    payload = json.dumps(
        {
            "type": TELEMETRY,
            "spans": [{"name": "client.page_load", "duration_ms": 5.0}],
        }
    ).encode("utf-8")

    telemetry = parse_client_telemetry(payload)

    assert telemetry is not None
    assert telemetry.spans == (
        TelemetrySpan(name="client.page_load", duration_ms=5.0),
    )


def test_parse_client_telemetry_drops_invalid_spans() -> None:
    payload = {
        "type": TELEMETRY,
        "spans": [
            {"name": "ok", "duration_ms": 10},
            {"name": "", "duration_ms": 10},
            {"name": "missing"},
            {"name": "bool", "duration_ms": True},
            {"name": "negative", "duration_ms": -1},
            {"name": "nan", "duration_ms": float("nan")},
            {"name": "string", "duration_ms": "10"},
            "not-an-object",
        ],
    }

    telemetry = parse_client_telemetry(json.dumps(payload))

    assert telemetry == ClientTelemetry(
        spans=(TelemetrySpan(name="ok", duration_ms=10.0),)
    )


@pytest.mark.parametrize(
    "data",
    [
        "not json",
        b"",
        json.dumps([1, 2, 3]),
        json.dumps({"type": TELEMETRY}),
        json.dumps({"type": TELEMETRY, "spans": "nope"}),
        json.dumps({"type": TELEMETRY, "spans": []}),
        json.dumps(
            {"type": TELEMETRY, "spans": [{"name": "x", "duration_ms": -2}]}
        ),
        json.dumps({"type": "cc.unknown", "spans": []}),
    ],
)
def test_parse_client_telemetry_returns_none_for_unusable_packets(
    data: bytes | str,
) -> None:
    assert parse_client_telemetry(data) is None


def test_telemetry_and_parent_commands_parse_independently() -> None:
    telemetry_packet = json.dumps(
        {
            "type": TELEMETRY,
            "spans": [{"name": "client.page_load", "duration_ms": 1}],
        }
    )

    assert parse_client_telemetry(telemetry_packet) is not None
    assert parse_parent_command(telemetry_packet) is None
    assert parse_parent_command(json.dumps({"type": EXIT})) is not None
    assert parse_parent_command(json.dumps({"type": LEVEL_ADJUST, "delta": 1})) is not None
    assert parse_client_telemetry(json.dumps({"type": EXIT})) is None


# --- startup chain collector ----------------------------------------------


def test_gateway_span_is_logged_with_session_and_duration() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)

    collector.record_gateway_span("gateway.ctx_connect", 120.44)

    spans = recorder.with_key("startup_span")
    assert spans == [
        {
            "session_id": "sess-1",
            "source": "gateway",
            "name": "gateway.ctx_connect",
            "duration_ms": 120.4,
        }
    ]


def test_client_and_gateway_spans_merge_into_one_startup_chain_log() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_gateway_span("gateway.ctx_connect", 100.0)
    collector.record_gateway_span("gateway.load_profile", 20.0)

    collector.record_client_telemetry(
        ClientTelemetry(
            spans=(
                TelemetrySpan("client.page_load", 50.0),
                TelemetrySpan("client.tap_to_token", 30.0),
            )
        )
    )
    assert recorder.with_key("startup_chain") == []

    collector.mark_gateway_complete()

    chains = recorder.with_key("startup_chain")
    assert chains == [
        {
            "session_id": "sess-1",
            "complete": True,
            "spans": [
                {
                    "name": "client.page_load",
                    "duration_ms": 50.0,
                    "source": "client",
                },
                {
                    "name": "client.tap_to_token",
                    "duration_ms": 30.0,
                    "source": "client",
                },
                {
                    "name": "gateway.ctx_connect",
                    "duration_ms": 100.0,
                    "source": "gateway",
                },
                {
                    "name": "gateway.load_profile",
                    "duration_ms": 20.0,
                    "source": "gateway",
                },
            ],
        }
    ]


def test_chain_emits_once_when_client_telemetry_arrives_first() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_gateway_span("gateway.ctx_connect", 100.0)
    collector.record_client_telemetry(
        ClientTelemetry(spans=(TelemetrySpan("client.page_load", 50.0),))
    )

    collector.mark_gateway_complete()
    collector.record_client_telemetry(
        ClientTelemetry(spans=(TelemetrySpan("client.token_to_connect", 10.0),))
    )
    collector.finish()

    assert len(recorder.with_key("startup_chain")) == 1


def test_repeated_client_span_name_does_not_duplicate_the_span() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_client_telemetry(
        ClientTelemetry(spans=(TelemetrySpan("client.page_load", 50.0),))
    )
    collector.record_client_telemetry(
        ClientTelemetry(spans=(TelemetrySpan("client.page_load", 99.0),))
    )
    collector.record_gateway_span("gateway.ctx_connect", 10.0)

    collector.mark_gateway_complete()

    chain = recorder.with_key("startup_chain")[0]
    assert [span for span in chain["spans"] if span["name"] == "client.page_load"] == [
        {"name": "client.page_load", "duration_ms": 50.0, "source": "client"}
    ]


def test_finish_emits_gateway_only_chain_when_client_telemetry_never_arrives() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_gateway_span("gateway.ctx_connect", 100.0)
    collector.mark_gateway_complete()
    assert recorder.with_key("startup_chain") == []

    collector.finish()
    collector.finish()

    chains = recorder.with_key("startup_chain")
    assert len(chains) == 1
    assert chains[0]["complete"] is True
    assert chains[0]["spans"] == [
        {
            "name": "gateway.ctx_connect",
            "duration_ms": 100.0,
            "source": "gateway",
        }
    ]


def test_finish_marks_an_incomplete_chain_when_greeting_never_started() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_gateway_span("gateway.ctx_connect", 100.0)
    collector.record_client_telemetry(
        ClientTelemetry(spans=(TelemetrySpan("client.page_load", 50.0),))
    )

    collector.finish()

    chains = recorder.with_key("startup_chain")
    assert len(chains) == 1
    assert chains[0]["complete"] is False


def test_finish_without_any_spans_logs_nothing() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)

    collector.finish()

    assert recorder.with_key("startup_chain") == []


@pytest.mark.parametrize("duration", [-1.0, float("inf"), float("nan")])
def test_invalid_gateway_duration_is_rejected(duration: float) -> None:
    collector = StartupChainCollector(
        session_id="sess-1", logger=RecordingLogger()
    )

    with pytest.raises(ValueError):
        collector.record_gateway_span("bad", duration)


def test_bool_gateway_duration_is_rejected() -> None:
    collector = StartupChainCollector(
        session_id="sess-1", logger=RecordingLogger()
    )

    with pytest.raises(TypeError):
        collector.record_gateway_span("bad", True)  # type: ignore[arg-type]


# --- interaction quality collector ----------------------------------------


def test_false_interruption_resumed_counts_and_logs() -> None:
    recorder = RecordingLogger()
    quality = InteractionQualityCollector(
        session_id="sess-1", logger=recorder
    )

    quality.on_false_interruption(resumed=False)
    assert quality.false_interruption_count == 0
    assert recorder.with_key("false_interruption") == []

    quality.on_false_interruption(resumed=True)
    quality.on_false_interruption(resumed=True)

    assert quality.false_interruption_count == 2
    assert recorder.with_key("false_interruption") == [
        {"session_id": "sess-1", "count": 1, "resumed": True},
        {"session_id": "sess-1", "count": 2, "resumed": True},
    ]


def test_barge_in_response_measures_onset_to_agent_stop() -> None:
    recorder = RecordingLogger()
    quality = InteractionQualityCollector(
        session_id="sess-1", logger=recorder
    )
    quality.on_barge_in_onset(10.0)
    quality.on_agent_stopped_speaking(10.18)

    response_ms = quality.on_barge_in_committed()

    assert response_ms == pytest.approx(180.0)
    assert quality.barge_in_count == 1
    assert quality.response_samples_ms == (pytest.approx(180.0),)
    assert recorder.with_key("barge_in_response") == [
        {"session_id": "sess-1", "count": 1, "response_ms": 180.0}
    ]


def test_barge_in_without_a_stop_event_records_no_response_sample() -> None:
    recorder = RecordingLogger()
    quality = InteractionQualityCollector(
        session_id="sess-1", logger=recorder
    )
    quality.on_barge_in_onset(10.0)

    response_ms = quality.on_barge_in_committed()

    assert response_ms is None
    assert quality.barge_in_count == 1
    assert quality.response_samples_ms == ()
    assert recorder.with_key("barge_in_response") == [
        {"session_id": "sess-1", "count": 1, "response_ms": None}
    ]


def test_barge_in_without_onset_has_no_response_sample() -> None:
    recorder = RecordingLogger()
    quality = InteractionQualityCollector(
        session_id="sess-1", logger=recorder
    )

    response_ms = quality.on_barge_in_committed()

    assert response_ms is None
    assert quality.barge_in_count == 1
    assert quality.response_samples_ms == ()
    assert recorder.with_key("barge_in_response") == [
        {"session_id": "sess-1", "count": 1, "response_ms": None}
    ]


def test_false_interruption_discards_the_pending_barge_in_onset() -> None:
    quality = InteractionQualityCollector(logger=RecordingLogger())
    quality.on_barge_in_onset(1.0)
    quality.on_agent_stopped_speaking(1.2)

    quality.on_false_interruption(resumed=True)

    assert quality.on_barge_in_committed() is None


def test_negative_stop_delta_clamps_to_zero() -> None:
    quality = InteractionQualityCollector(logger=RecordingLogger())
    quality.on_barge_in_onset(2.0)
    quality.on_agent_stopped_speaking(1.9)

    response_ms = quality.on_barge_in_committed()

    assert response_ms == pytest.approx(0.0)


# --- wasted generation tracker (ADR-0010) ---------------------------------


def test_wasted_generations_are_generation_attempts_minus_final_replies() -> None:
    tracker = WastedGenerationTracker()

    tracker.on_reply_generation()
    tracker.on_reply_generation()
    tracker.on_final_reply("Hello there.")

    assert tracker.wasted_count == 1


def test_wasted_generations_never_go_negative() -> None:
    tracker = WastedGenerationTracker()

    tracker.on_final_reply("Hello there.")

    assert tracker.wasted_count == 0


def test_wasted_tokens_estimate_uses_the_billed_token_difference() -> None:
    tracker = WastedGenerationTracker()
    tracker.on_final_reply("x" * 40)  # ~10 tokens at 4 chars per token
    tracker.on_usage(completion_tokens=100)

    assert tracker.wasted_tokens_estimated == 90


def test_wasted_tokens_estimate_clamps_to_zero() -> None:
    tracker = WastedGenerationTracker()
    tracker.on_final_reply("x" * 40)
    tracker.on_usage(completion_tokens=5)

    assert tracker.wasted_tokens_estimated == 0


# --- gateway startup tracker ----------------------------------------------


def _collector_with_client_span() -> tuple[
    StartupChainCollector, RecordingLogger
]:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_client_telemetry(
        ClientTelemetry(spans=(TelemetrySpan("client.page_load", 50.0),))
    )
    return collector, recorder


def test_startup_tracker_waits_for_the_greeting_first_frame() -> None:
    collector, recorder = _collector_with_client_span()
    clock = FixedClock(0.0, 1.0, 1.0, 1.3)
    tracker = GatewayStartupTracker(
        collector, greeting_expected=True, clock=clock
    )

    tracker.on_session_ready()
    assert recorder.with_key("startup_chain") == []

    tracker.on_agent_speaking()

    chains = recorder.with_key("startup_chain")
    assert len(chains) == 1
    chain = chains[0]
    assert chain["complete"] is True
    assert chain["spans"] == [
        {"name": "client.page_load", "duration_ms": 50.0, "source": "client"},
        {
            "name": "gateway.session_start",
            "duration_ms": 1000.0,
            "source": "gateway",
        },
        {
            "name": "gateway.greeting_first_frame",
            "duration_ms": 300.0,
            "source": "gateway",
        },
    ]


def test_startup_tracker_completes_without_a_greeting() -> None:
    collector, recorder = _collector_with_client_span()
    clock = FixedClock(0.0, 0.5)
    tracker = GatewayStartupTracker(
        collector, greeting_expected=False, clock=clock
    )

    tracker.on_session_ready()
    tracker.on_agent_speaking()

    chains = recorder.with_key("startup_chain")
    assert len(chains) == 1
    assert [span["name"] for span in chains[0]["spans"]] == [
        "client.page_load",
        "gateway.session_start",
    ]
    assert chains[0]["spans"][1]["duration_ms"] == 500.0
    assert chains[0]["complete"] is True


def test_startup_tracker_leaves_the_chain_incomplete_if_greeting_never_starts() -> None:
    collector, recorder = _collector_with_client_span()
    tracker = GatewayStartupTracker(
        collector,
        greeting_expected=True,
        clock=FixedClock(0.0, 1.0, 1.0),
    )

    tracker.on_session_ready()
    assert recorder.with_key("startup_chain") == []

    collector.finish()

    chains = recorder.with_key("startup_chain")
    assert len(chains) == 1
    assert chains[0]["complete"] is False
    assert [span["name"] for span in chains[0]["spans"]] == [
        "client.page_load",
        "gateway.session_start",
    ]


# --- gateway integration at the seam --------------------------------------


def _agent(
    profile: Any,
    *,
    telemetry: StartupChainCollector | None = None,
    agent_is_speaking: bool = True,
    clock: Any = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: agent_is_speaking,
        telemetry=telemetry,
        clock=clock,
    )


def _user_state(old: str, new: str, *, at: float) -> UserStateChangedEvent:
    return UserStateChangedEvent(old_state=old, new_state=new, created_at=at)


def _commit_turn(agent: GatewayAgent, transcript: str = "cat") -> None:
    message = llm.ChatMessage(role="user", content=[transcript])
    asyncio.run(agent.on_user_turn_completed(llm.ChatContext.empty(), message))


def test_gateway_counts_false_interruptions_on_the_profile() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=lambda: 100.0
    )
    agent = _agent(profile)

    agent.on_user_state_changed(_user_state("listening", "speaking", at=1.0))
    agent.on_agent_false_interruption(
        AgentFalseInterruptionEvent(resumed=True)
    )
    # The noise neither counts as a barge-in nor records a response sample.
    _commit_turn(agent, "hi")

    assert profile.false_interruption_count == 1
    assert profile.barge_in_count == 0
    metrics = profile.build_parent_report()["metrics"]
    assert metrics["false_interruption_count"] == 1
    assert metrics["barge_in_count"] == 0
    assert metrics["avg_barge_in_response_ms"] == 0


def test_gateway_measures_barge_in_response_to_agent_stop() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=lambda: 10.5
    )
    agent = _agent(profile, clock=lambda: 10.5)

    agent.on_user_state_changed(_user_state("listening", "speaking", at=10.0))
    agent.on_agent_state_changed(
        AgentStateChangedEvent(
            old_state="speaking", new_state="listening", created_at=10.12
        )
    )
    _commit_turn(agent, "cat")

    assert profile.barge_in_count == 1
    assert profile.barge_in_response_samples == (
        pytest.approx(120.0),
    )
    report = profile.build_parent_report()
    assert report["metrics"]["barge_in_count"] == 1
    assert report["metrics"]["avg_barge_in_response_ms"] == 120


def test_gateway_barge_in_without_stop_event_does_not_inflate_the_average() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=lambda: 10.3
    )
    agent = _agent(profile, clock=lambda: 10.3)

    agent.on_user_state_changed(_user_state("listening", "speaking", at=10.0))
    _commit_turn(agent, "cat")

    assert profile.barge_in_count == 1
    assert profile.barge_in_response_samples == ()
    report = profile.build_parent_report()
    assert report["metrics"]["barge_in_count"] == 1
    assert report["metrics"]["avg_barge_in_response_ms"] == 0


def test_gateway_ignores_agent_state_changes_without_a_barge_in_onset() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=lambda: 10.0
    )
    agent = _agent(profile)

    agent.on_agent_state_changed(
        AgentStateChangedEvent(
            old_state="speaking", new_state="listening", created_at=10.5
        )
    )

    assert profile.barge_in_response_samples == ()


def test_client_telemetry_packet_feeds_the_startup_chain_collector() -> None:
    recorder = RecordingLogger()
    collector = StartupChainCollector(session_id="sess-1", logger=recorder)
    collector.record_gateway_span("gateway.ctx_connect", 100.0)
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=lambda: 100.0
    )
    agent = _agent(profile, telemetry=collector)

    agent.on_parent_data(
        json.dumps(
            {
                "type": TELEMETRY,
                "spans": [
                    {"name": "client.page_load", "duration_ms": 40.0},
                    {"name": "client.tap_to_token", "duration_ms": 60.0},
                ],
            }
        )
    )
    collector.mark_gateway_complete()

    chains = recorder.with_key("startup_chain")
    assert len(chains) == 1
    assert chains[0]["session_id"] == "sess-1"
    assert [span["name"] for span in chains[0]["spans"]] == [
        "client.page_load",
        "client.tap_to_token",
        "gateway.ctx_connect",
    ]


def test_malformed_telemetry_is_ignored_without_breaking_the_agent() -> None:
    telemetry = StartupChainCollector(
        session_id="sess-1", logger=RecordingLogger()
    )
    profile = ChildEnglishProfile(
        initial_level_override=2, clock=lambda: 100.0
    )
    agent = _agent(profile, telemetry=telemetry)

    agent.on_parent_data(
        json.dumps({"type": TELEMETRY, "spans": "not-a-list"})
    )
    agent.on_parent_data("not json")

    assert telemetry.emitted is False
