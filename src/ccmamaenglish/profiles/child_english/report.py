"""The structured parent report for one child-English session.

The report is the single data source for the parent backend. It contains only
text and metrics -- never audio. :class:`ReportConfig` owns the one product
decision the report makes: when to suggest a downgrade. The assembly itself
stays in :mod:`report` so the profile orchestrator only collects its state and
hands it over.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..._util import WORD_RE, require_positive_int, require_positive_number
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
    "ReportInput",
    "ReportTurn",
    "build_parent_report",
    "extract_english_words",
    "iso_utc",
    "persist_parent_report",
    "suggested_action",
]

DEFAULT_DOWNGRADE_STUCK_RATIO = 0.4
DEFAULT_DOWNGRADE_MIN_TURNS = 10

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
        ratio = require_positive_number(
            self.downgrade_stuck_ratio, "downgrade_stuck_ratio"
        )
        if ratio > 1:
            raise ValueError(
                "downgrade_stuck_ratio must be greater than 0 and at most 1"
            )
        require_positive_int(self.downgrade_min_turns, "downgrade_min_turns")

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


@dataclass(frozen=True)
class ReportTurn:
    """One child turn plus the reply metadata paired with it."""

    turn: TurnRecord
    ai_text: str = ""
    ai_mode: Mode = "immersion"
    ai_level: int = MIN_LEVEL


@dataclass(frozen=True)
class ReportInput:
    """Everything ``build_parent_report`` needs, bundled in one value.

    The profile collects its state into this value, so the report assembly
    never grows a long parallel-argument list and cannot drift out of order.
    """

    session_id: str
    child_id: str
    started_at: float | None
    ended_at: float | None
    initial_level: int
    final_level: int
    turns: Sequence[ReportTurn]
    silences: Sequence[SilenceRecord]
    level_changes: Sequence[LevelChangeEvent]
    stuck_count: int
    scaffold_count: int
    latency_samples: Sequence[float]
    vocab_pool: Sequence[str]
    parent_decision: str | None
    parent_applied_at: float | None
    config: ReportConfig


def extract_english_words(transcripts: Sequence[str]) -> tuple[str, ...]:
    """Extract unique lowercase English words from child transcripts."""
    words = {
        word.casefold()
        for transcript in transcripts
        for word in WORD_RE.findall(transcript)
    }
    return tuple(sorted(words))


def build_parent_report(payload: ReportInput) -> dict[str, object]:
    """Assemble the JSON-serializable Part A report.

    Missing latency samples produce ``0`` (documented: no sample was reported,
    rather than an invented value).
    """
    total_turns = len(payload.turns)
    action, suggested_level = suggested_action(
        stuck_count=payload.stuck_count,
        total_turns=total_turns,
        final_level=payload.final_level,
        config=payload.config,
    )

    ended = payload.ended_at if payload.ended_at is not None else payload.started_at
    started = payload.started_at if payload.started_at is not None else ended
    duration = (
        int(round(ended - started))
        if started is not None and ended is not None
        else 0
    )

    words = extract_english_words(
        [entry.turn.transcript for entry in payload.turns]
    )
    pool = {word.casefold() for word in payload.vocab_pool}
    avg_latency = (
        int(round(sum(payload.latency_samples) / len(payload.latency_samples)))
        if payload.latency_samples
        else 0
    )

    report_turns: list[dict[str, object]] = []
    for entry in payload.turns:
        signal = entry.turn.signal
        report_turns.append(
            {
                "seq": entry.turn.seq,
                "child_text": entry.turn.transcript,
                "child_signal": _SIGNAL_TO_REPORT[signal],
                "ai_text": entry.ai_text,
                "ai_mode": entry.ai_mode,
                "ai_level": entry.ai_level,
                "is_stuck_highlight": signal in _STUCK_SIGNALS,
            }
        )

    events = [
        {**event.as_dict(), "at": iso_utc(event.at)}
        for event in payload.level_changes
    ]

    return {
        "session": {
            "session_id": payload.session_id,
            "child_id": payload.child_id,
            "started_at": iso_utc(started) if started is not None else None,
            "ended_at": iso_utc(ended) if ended is not None else None,
            "duration_seconds": duration,
            "initial_level": payload.initial_level,
            "final_level": payload.final_level,
            "suggested_action": action,
            "suggested_level": suggested_level,
        },
        "metrics": {
            "total_turns": total_turns,
            "fluent_count": _count(payload.turns, TurnSignal.FLUENT),
            "chinese_fluent_count": _count(
                payload.turns, TurnSignal.PARTIAL_SUCCESS
            ),
            "help_request_count": _count(payload.turns, TurnSignal.HELP),
            "stuck_count": payload.stuck_count,
            "scaffold_count": payload.scaffold_count,
            "avg_response_latency_ms": avg_latency,
            "silence_total_ms": int(
                round(sum(s.duration for s in payload.silences) * 1000)
            ),
            "vocab_unique": len(words),
            "vocab_target_hit": sum(1 for word in words if word in pool),
            "level_change_events": events,
        },
        "level_change_events": events,
        "turns": report_turns,
        "parent_action": {
            "suggested_action": action,
            "parent_decision": payload.parent_decision,
            "applied_at": (
                iso_utc(payload.parent_applied_at)
                if payload.parent_applied_at is not None
                else None
            ),
        },
    }


def _count(turns: Sequence[ReportTurn], signal: TurnSignal) -> int:
    return sum(1 for entry in turns if entry.turn.signal is signal)
