"""The structured parent report for one child-English session.

The report is the single data source for the parent backend. It contains only
text and metrics -- never audio. :class:`ReportConfig` owns the one product
decision the report makes: when to suggest a downgrade. The assembly itself
stays in :mod:`report` so the profile orchestrator only collects its state and
hands it over.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ...report_store import persist_parent_report
from ..base import MIN_LEVEL, Mode
from .signal_classifier import (
    LevelChangeEvent,
    SilenceRecord,
    TurnRecord,
    TurnSignal,
)

__all__ = [
    "ReportConfig",
    "build_parent_report",
    "extract_english_words",
    "iso_utc",
    "persist_parent_report",
    "suggested_action",
]

DEFAULT_DOWNGRADE_STUCK_RATIO = 0.4
DEFAULT_DOWNGRADE_MIN_TURNS = 10

ENGLISH_WORD_RE = re.compile(r"[A-Za-z]+")

#: PENDING is the classifier's "no committed child turn" value. The report
#: schema names that case ``silence``.
_SIGNAL_TO_REPORT: dict[TurnSignal, str] = {
    TurnSignal.FLUENT: "fluent",
    TurnSignal.PARTIAL_SUCCESS: "partial_success",
    TurnSignal.HELP: "help",
    TurnSignal.STUCK: "stuck",
    TurnSignal.PENDING: "silence",
}
_STUCK_SIGNALS = frozenset({TurnSignal.HELP, TurnSignal.STUCK})


@dataclass(frozen=True)
class ReportConfig:
    """Thresholds for the report's ``suggested_action`` recommendation.

    A session suggests a one-level downgrade when at least
    ``downgrade_stuck_ratio`` of the child's turns were stuck and the session
    had at least ``downgrade_min_turns`` turns to judge from. Downgrades never
    go below L1.
    """

    downgrade_stuck_ratio: float = DEFAULT_DOWNGRADE_STUCK_RATIO
    downgrade_min_turns: int = DEFAULT_DOWNGRADE_MIN_TURNS

    def __post_init__(self) -> None:
        ratio = self.downgrade_stuck_ratio
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
            raise TypeError("downgrade_stuck_ratio must be a number")
        if not 0 < ratio <= 1:
            raise ValueError(
                "downgrade_stuck_ratio must be greater than 0 and at most 1"
            )
        turns = self.downgrade_min_turns
        if isinstance(turns, bool) or not isinstance(turns, int):
            raise TypeError("downgrade_min_turns must be an int")
        if turns <= 0:
            raise ValueError("downgrade_min_turns must be a positive integer")

    def to_dict(self) -> dict[str, object]:
        return {
            "downgrade_stuck_ratio": self.downgrade_stuck_ratio,
            "downgrade_min_turns": self.downgrade_min_turns,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ReportConfig:
        return cls(
            downgrade_stuck_ratio=data["downgrade_stuck_ratio"],
            downgrade_min_turns=data["downgrade_min_turns"],
        )


def iso_utc(timestamp: float) -> str:
    """Render a wall-clock timestamp as an ISO8601 UTC string."""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def suggested_action(
    *,
    stuck_count: int,
    total_turns: int,
    final_level: int,
    config: ReportConfig,
) -> tuple[str, int | None]:
    """Return ``(action, suggested_level)`` for the session summary.

    The floor is L1: at the lowest level the action can still be
    ``suggest_downgrade`` but the suggested level stays 1.
    """
    ratio = stuck_count / max(total_turns, 1)
    if total_turns >= config.downgrade_min_turns and ratio >= config.downgrade_stuck_ratio:
        return "suggest_downgrade", max(MIN_LEVEL, final_level - 1)
    return "keep", None


def extract_english_words(transcripts: Sequence[str]) -> tuple[str, ...]:
    """Extract unique lowercase English words from child transcripts."""
    words = {
        word.casefold()
        for transcript in transcripts
        for word in ENGLISH_WORD_RE.findall(transcript)
    }
    return tuple(sorted(words))


def build_parent_report(
    *,
    session_id: str,
    child_id: str,
    started_at: float | None,
    ended_at: float | None,
    initial_level: int,
    final_level: int,
    turns: Sequence[TurnRecord],
    silences: Sequence[SilenceRecord],
    level_changes: Sequence[LevelChangeEvent],
    stuck_count: int,
    scaffold_count: int,
    latency_samples: Sequence[float],
    ai_texts: Sequence[str],
    ai_modes: Sequence[Mode],
    ai_levels: Sequence[int],
    vocab_pool: Sequence[str],
    parent_decision: str | None,
    parent_applied_at: float | None,
    config: ReportConfig,
) -> dict[str, object]:
    """Assemble the JSON-serializable Part A report.

    ``ai_texts`` / ``ai_modes`` / ``ai_levels`` are aligned with ``turns``.
    Missing latency samples produce ``0`` (documented: no sample was reported,
    rather than an invented value).
    """
    total_turns = len(turns)
    action, suggested_level = suggested_action(
        stuck_count=stuck_count,
        total_turns=total_turns,
        final_level=final_level,
        config=config,
    )

    ended = ended_at if ended_at is not None else started_at
    started = started_at if started_at is not None else ended
    duration = (
        int(round(ended - started))
        if started is not None and ended is not None
        else 0
    )

    words = extract_english_words([turn.transcript for turn in turns])
    pool = {word.casefold() for word in vocab_pool}
    avg_latency = (
        int(round(sum(latency_samples) / len(latency_samples)))
        if latency_samples
        else 0
    )

    report_turns: list[dict[str, object]] = []
    for index, turn in enumerate(turns):
        signal = turn.signal
        report_turns.append(
            {
                "seq": turn.seq,
                "child_text": turn.transcript,
                "child_signal": _SIGNAL_TO_REPORT[signal],
                "ai_text": ai_texts[index],
                "ai_mode": ai_modes[index],
                "ai_level": ai_levels[index],
                "is_stuck_highlight": signal in _STUCK_SIGNALS,
            }
        )

    events = [
        {**event.as_dict(), "at": iso_utc(event.at)}
        for event in level_changes
    ]

    return {
        "session": {
            "session_id": session_id,
            "child_id": child_id,
            "started_at": iso_utc(started) if started is not None else None,
            "ended_at": iso_utc(ended) if ended is not None else None,
            "duration_seconds": duration,
            "initial_level": initial_level,
            "final_level": final_level,
            "suggested_action": action,
            "suggested_level": suggested_level,
        },
        "metrics": {
            "total_turns": total_turns,
            "fluent_count": _count(turns, TurnSignal.FLUENT),
            "chinese_fluent_count": _count(turns, TurnSignal.PARTIAL_SUCCESS),
            "help_request_count": _count(turns, TurnSignal.HELP),
            "stuck_count": stuck_count,
            "scaffold_count": scaffold_count,
            "avg_response_latency_ms": avg_latency,
            "silence_total_ms": int(round(sum(s.duration for s in silences) * 1000)),
            "vocab_unique": len(words),
            "vocab_target_hit": sum(1 for word in words if word in pool),
            "level_change_events": events,
        },
        "level_change_events": events,
        "turns": report_turns,
        "parent_action": {
            "suggested_action": action,
            "parent_decision": parent_decision,
            "applied_at": (
                iso_utc(parent_applied_at)
                if parent_applied_at is not None
                else None
            ),
        },
    }


def _count(turns: Sequence[TurnRecord], signal: TurnSignal) -> int:
    return sum(1 for turn in turns if turn.signal is signal)
