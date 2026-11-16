"""Per-turn latency extraction and aggregation for the voice gateway.

Pure data code: no audio, network, or profile imports. The only LiveKit types
are the event and chat-message models used to read ``ChatMessage.metrics``.

Metric mapping (LiveKit Agents 1.8.11 ``ChatMessage.metrics``)
--------------------------------------------------------------
``ttft_ms``
    Assistant ``e2e_latency``: the child stops speaking -> the first agent
    audio frame reaches playback. This is the ticket's "TTFT = first audio
    packet" and the value compared against the < 800 ms target.
``first_response_ms``
    Assistant ``llm_node_ttft``: LLM generation start -> first generated
    token. This is the text-side "first response" latency.
Supporting fields
    User ``transcription_delay`` / ``end_of_turn_delay`` /
    ``on_user_turn_completed_delay`` and assistant ``llm_node_ttfs`` /
    ``tts_node_ttfb`` / ``playback_latency``. They are logged alongside TTFT
    so a regression can be attributed to ASR, endpointing, LLM, or TTS.

All durations are milliseconds. Missing metrics stay ``None``; an assistant
message without ``e2e_latency`` produces no sample (the reply was interrupted
before its first audio frame).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from livekit.agents import llm
from livekit.agents.voice import ConversationItemAddedEvent

logger = logging.getLogger(__name__)

TARGET_TTFT_MS = 800.0
"""Ticket 03 latency target: first audio packet under 800 ms."""

DEFAULT_WINDOW_TURNS = 20
"""Turns per rolling TTFT distribution."""


def _ms(value: float | None) -> float | None:
    return None if value is None else float(value) * 1000.0


@dataclass(frozen=True)
class UserTimings:
    """Latency components carried on the user ``ChatMessage``."""

    transcription_delay_ms: float | None = None
    end_of_turn_delay_ms: float | None = None
    on_user_turn_completed_delay_ms: float | None = None


@dataclass(frozen=True)
class TurnLatency:
    """One completed assistant turn, in milliseconds."""

    ttft_ms: float
    first_response_ms: float | None = None
    transcription_delay_ms: float | None = None
    end_of_turn_delay_ms: float | None = None
    on_user_turn_completed_delay_ms: float | None = None
    llm_ttfs_ms: float | None = None
    tts_ttfb_ms: float | None = None
    playback_latency_ms: float | None = None
    interrupted: bool = False


@dataclass(frozen=True)
class LatencySummary:
    """Distribution of TTFT samples over one rolling window."""

    count: int
    min_ms: float
    p50_ms: float
    p90_ms: float
    max_ms: float
    target_ms: float
    hit_rate: float
    interrupted_turns: int


def extract_user_timings(metrics: Mapping[str, Any] | None) -> UserTimings:
    """Read the user-side delay fields, tolerating absent metrics."""
    data = metrics or {}
    return UserTimings(
        transcription_delay_ms=_ms(data.get("transcription_delay")),
        end_of_turn_delay_ms=_ms(data.get("end_of_turn_delay")),
        on_user_turn_completed_delay_ms=_ms(
            data.get("on_user_turn_completed_delay")
        ),
    )


def extract_turn_latency(
    metrics: Mapping[str, Any] | None,
    *,
    user: UserTimings | None = None,
    interrupted: bool = False,
) -> TurnLatency | None:
    """Build a sample from assistant metrics, or ``None`` without TTFT."""
    data = metrics or {}
    e2e = data.get("e2e_latency")
    if e2e is None:
        return None

    timings = user or UserTimings()
    return TurnLatency(
        ttft_ms=float(e2e) * 1000.0,
        first_response_ms=_ms(data.get("llm_node_ttft")),
        transcription_delay_ms=timings.transcription_delay_ms,
        end_of_turn_delay_ms=timings.end_of_turn_delay_ms,
        on_user_turn_completed_delay_ms=(
            timings.on_user_turn_completed_delay_ms
        ),
        llm_ttfs_ms=_ms(data.get("llm_node_ttfs")),
        tts_ttfb_ms=_ms(data.get("tts_node_ttfb")),
        playback_latency_ms=_ms(data.get("playback_latency")),
        interrupted=interrupted,
    )


def _percentile(sorted_values: Sequence[float], quantile: float) -> float:
    """Nearest-index percentile, matching the research notes' helper."""
    index = min(
        len(sorted_values) - 1,
        max(0, int(round((len(sorted_values) - 1) * quantile))),
    )
    return sorted_values[index]


def summarize(
    samples: Sequence[TurnLatency],
    *,
    target_ms: float = TARGET_TTFT_MS,
) -> LatencySummary | None:
    """Summarize TTFT (first audio) samples; ``None`` for an empty sequence."""
    if not samples:
        return None

    values = sorted(sample.ttft_ms for sample in samples)
    hits = sum(1 for value in values if value < target_ms)
    return LatencySummary(
        count=len(values),
        min_ms=values[0],
        p50_ms=_percentile(values, 0.50),
        p90_ms=_percentile(values, 0.90),
        max_ms=values[-1],
        target_ms=target_ms,
        hit_rate=hits / len(values),
        interrupted_turns=sum(
            1 for sample in samples if sample.interrupted
        ),
    )


def _turn_log_fields(sample: TurnLatency) -> dict[str, float | bool | None]:
    def rounded(value: float | None) -> float | None:
        return None if value is None else round(value, 1)

    return {
        "ttft_ms": rounded(sample.ttft_ms),
        "first_response_ms": rounded(sample.first_response_ms),
        "transcription_delay_ms": rounded(sample.transcription_delay_ms),
        "end_of_turn_delay_ms": rounded(sample.end_of_turn_delay_ms),
        "on_user_turn_completed_delay_ms": rounded(
            sample.on_user_turn_completed_delay_ms
        ),
        "llm_ttfs_ms": rounded(sample.llm_ttfs_ms),
        "tts_ttfb_ms": rounded(sample.tts_ttfb_ms),
        "playback_latency_ms": rounded(sample.playback_latency_ms),
        "interrupted": sample.interrupted,
    }


def _summary_log_fields(summary: LatencySummary) -> dict[str, float | int]:
    return {
        "turns": summary.count,
        "min_ms": round(summary.min_ms, 1),
        "p50_ms": round(summary.p50_ms, 1),
        "p90_ms": round(summary.p90_ms, 1),
        "max_ms": round(summary.max_ms, 1),
        "target_ms": summary.target_ms,
        "hit_rate": round(summary.hit_rate, 3),
        "interrupted_turns": summary.interrupted_turns,
    }


class TurnLatencyCollector:
    """Collect per-turn latency from finalized chat items and log a rolling distribution.

    Wire :meth:`on_conversation_item` to LiveKit's ``conversation_item_added``
    event. User timings are paired with the assistant message that follows.
    After every ``window`` completed turns, a distribution over the most recent
    ``window`` turns is logged (the session keeps a rolling per-session list).
    """

    def __init__(
        self,
        *,
        window: int = DEFAULT_WINDOW_TURNS,
        target_ms: float = TARGET_TTFT_MS,
        logger: logging.Logger = logger,
    ) -> None:
        if window <= 0:
            raise ValueError(f"window must be positive, got {window}")
        self.window = window
        self.target_ms = target_ms
        self._logger = logger
        self.samples: list[TurnLatency] = []
        self._pending_user: UserTimings | None = None

    def on_conversation_item(
        self, event: ConversationItemAddedEvent
    ) -> TurnLatency | None:
        """Handle one finalized conversation item; returns a sample if complete."""
        item = event.item
        if not isinstance(item, llm.ChatMessage):
            return None

        if item.role == "user":
            self._pending_user = extract_user_timings(item.metrics)
            return None
        if item.role != "assistant":
            return None

        user = self._pending_user
        self._pending_user = None
        sample = extract_turn_latency(
            item.metrics,
            user=user,
            interrupted=bool(item.interrupted),
        )
        if sample is None:
            return None

        self.samples.append(sample)
        fields = _turn_log_fields(sample)
        self._logger.info("turn latency: %s", fields, extra={"turn_latency": fields})

        if len(self.samples) % self.window == 0:
            self.log_summary()
        return sample

    def log_summary(self) -> LatencySummary | None:
        """Log a distribution over the latest ``window`` samples, if any."""
        summary = summarize(
            self.samples[-self.window :], target_ms=self.target_ms
        )
        if summary is None:
            return None

        fields = _summary_log_fields(summary)
        self._logger.info(
            "ttft distribution (last %d turns): %s",
            summary.count,
            fields,
            extra={"ttft_distribution": fields},
        )
        return summary
