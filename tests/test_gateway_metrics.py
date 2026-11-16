"""Per-turn latency extraction and aggregation, without audio or network."""

from __future__ import annotations

from typing import Any

import pytest
from livekit.agents import llm
from livekit.agents.voice import ConversationItemAddedEvent

from ccmamaenglish.gateway.metrics import (
    TARGET_TTFT_MS,
    TurnLatency,
    TurnLatencyCollector,
    extract_turn_latency,
    extract_user_timings,
    summarize,
)


class RecordingLogger:
    """Captures ``logger.info`` calls so aggregation can be asserted."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, Any]]] = []

    def info(
        self,
        message: str,
        *args: object,
        extra: dict[str, Any] | None = None,
    ) -> None:
        rendered = message % args if args else message
        self.records.append((rendered, dict(extra or {})))


def _assistant(
    metrics: dict[str, float],
    *,
    interrupted: bool = False,
) -> llm.ChatMessage:
    return llm.ChatMessage(
        role="assistant",
        content=["hello"],
        metrics=metrics,
        interrupted=interrupted,
    )


def _sample(ttft_ms: float, *, interrupted: bool = False) -> TurnLatency:
    return TurnLatency(ttft_ms=ttft_ms, interrupted=interrupted)


def test_ttft_is_e2e_latency_and_first_response_is_llm_ttft() -> None:
    sample = extract_turn_latency(
        {
            "e2e_latency": 0.72,
            "llm_node_ttft": 0.31,
            "llm_node_ttfs": 0.42,
            "tts_node_ttfb": 0.12,
            "playback_latency": 0.01,
        }
    )

    assert sample is not None
    assert sample.ttft_ms == pytest.approx(720.0)
    assert sample.first_response_ms == pytest.approx(310.0)
    assert sample.llm_ttfs_ms == pytest.approx(420.0)
    assert sample.tts_ttfb_ms == pytest.approx(120.0)
    assert sample.playback_latency_ms == pytest.approx(10.0)


def test_missing_e2e_latency_yields_no_sample() -> None:
    assert extract_turn_latency(None) is None
    assert extract_turn_latency({}) is None
    assert extract_turn_latency({"llm_node_ttft": 0.3}) is None


def test_partial_metrics_keep_ttft_and_leave_absent_fields_none() -> None:
    sample = extract_turn_latency({"e2e_latency": 0.9})

    assert sample is not None
    assert sample.ttft_ms == pytest.approx(900.0)
    assert sample.first_response_ms is None
    assert sample.llm_ttfs_ms is None
    assert sample.tts_ttfb_ms is None
    assert sample.playback_latency_ms is None


def test_user_timings_are_extracted_from_the_user_message() -> None:
    timings = extract_user_timings(
        {
            "transcription_delay": 0.11,
            "end_of_turn_delay": 0.25,
            "on_user_turn_completed_delay": 0.03,
        }
    )

    assert timings.transcription_delay_ms == pytest.approx(110.0)
    assert timings.end_of_turn_delay_ms == pytest.approx(250.0)
    assert timings.on_user_turn_completed_delay_ms == pytest.approx(30.0)


def test_missing_user_metrics_are_all_none() -> None:
    timings = extract_user_timings(None)

    assert timings.transcription_delay_ms is None
    assert timings.end_of_turn_delay_ms is None
    assert timings.on_user_turn_completed_delay_ms is None


def test_summary_reports_distribution_and_target_hit_rate() -> None:
    samples = [
        _sample(value)
        for value in (100, 200, 300, 400, 500, 600, 700, 800, 900, 900, 1000)
    ]

    summary = summarize(samples)

    assert summary is not None
    assert summary.count == 11
    assert summary.min_ms == pytest.approx(100.0)
    assert summary.p50_ms == pytest.approx(600.0)
    assert summary.p90_ms == pytest.approx(900.0)
    assert summary.max_ms == pytest.approx(1000.0)
    assert summary.target_ms == TARGET_TTFT_MS
    # Strictly under the target: 100..700 pass, 800 does not.
    assert summary.hit_rate == pytest.approx(7 / 11)
    assert summary.interrupted_turns == 0


def test_summary_counts_interrupted_turns() -> None:
    samples = [_sample(500), _sample(900, interrupted=True)]

    summary = summarize(samples)

    assert summary is not None
    assert summary.interrupted_turns == 1


def test_summary_of_no_samples_is_none() -> None:
    assert summarize([]) is None


def test_collector_pairs_user_timings_with_the_next_assistant_message() -> None:
    collector = TurnLatencyCollector(window=20, logger=RecordingLogger())
    user = llm.ChatMessage(
        role="user",
        content=["cat"],
        metrics={
            "transcription_delay": 0.1,
            "end_of_turn_delay": 0.25,
        },
    )
    assistant = _assistant({"e2e_latency": 0.7, "llm_node_ttft": 0.3})

    assert collector.on_conversation_item(
        ConversationItemAddedEvent(item=user)
    ) is None
    sample = collector.on_conversation_item(
        ConversationItemAddedEvent(item=assistant)
    )

    assert sample is not None
    assert sample.ttft_ms == pytest.approx(700.0)
    assert sample.transcription_delay_ms == pytest.approx(100.0)
    assert sample.end_of_turn_delay_ms == pytest.approx(250.0)
    assert len(collector.samples) == 1


def test_collector_logs_every_completed_turn() -> None:
    recorder = RecordingLogger()
    collector = TurnLatencyCollector(window=20, logger=recorder)

    collector.on_conversation_item(
        ConversationItemAddedEvent(item=_assistant({"e2e_latency": 0.45}))
    )

    per_turn = [msg for msg, _ in recorder.records if "turn latency" in msg]
    assert len(per_turn) == 1
    assert "450" in per_turn[0]


def test_collector_skips_assistant_messages_without_e2e() -> None:
    collector = TurnLatencyCollector(window=20, logger=RecordingLogger())

    sample = collector.on_conversation_item(
        ConversationItemAddedEvent(item=_assistant({"llm_node_ttft": 0.3}))
    )

    assert sample is None
    assert collector.samples == []


def test_collector_ignores_user_messages_and_handoffs() -> None:
    collector = TurnLatencyCollector(window=20, logger=RecordingLogger())
    user = llm.ChatMessage(role="user", content=["hi"])

    assert collector.on_conversation_item(
        ConversationItemAddedEvent(item=user)
    ) is None
    assert collector.samples == []


def test_collector_logs_a_distribution_at_each_window_boundary() -> None:
    recorder = RecordingLogger()
    collector = TurnLatencyCollector(window=3, logger=recorder)

    for value in (100, 200, 300, 1_000, 1_000, 1_000):
        collector.on_conversation_item(
            ConversationItemAddedEvent(
                item=_assistant({"e2e_latency": value / 1000.0})
            )
        )

    distributions = [
        extra["ttft_distribution"]
        for msg, extra in recorder.records
        if "ttft distribution" in msg and "ttft_distribution" in extra
    ]
    assert len(distributions) == 2
    # The second summary rolls over the most recent window only.
    assert distributions[1]["turns"] == 3
    assert distributions[1]["p50_ms"] == pytest.approx(1000.0)
    assert distributions[1]["max_ms"] == pytest.approx(1000.0)


def test_empty_collector_log_summary_returns_none() -> None:
    assert TurnLatencyCollector(logger=RecordingLogger()).log_summary() is None
