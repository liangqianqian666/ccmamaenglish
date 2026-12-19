"""Session snapshot serialization.

``profile.py`` is the orchestrator. This module owns the JSON snapshot shape,
so the orchestrator only wires its collaborators together. The snapshot
continues the same session after a round-trip: level, history, ladder cursor,
topic, pending intervention, reply pairing and latency samples all survive.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from ..._util import optional_float
from ..base import Mode, SessionLifecycleConfig
from .scaffolding import Intervention, LadderStep
from .voice_config import VoiceConfig

STATE_VERSION = 1

_MODE_VALUES = ("immersion", "scaffolding")


def require_mode(value: object) -> Mode:
    """Validate a mode from untrusted state, raising on anything unknown."""
    if value not in _MODE_VALUES:
        raise ValueError(
            f"mode must be 'immersion' or 'scaffolding', got {value!r}"
        )
    return cast(Mode, value)


def mode_or_fallback(value: object, fallback: Mode) -> Mode:
    """Return a valid stored mode, or ``fallback`` for missing/corrupt values."""
    return cast(Mode, value) if value in _MODE_VALUES else fallback


@dataclass(frozen=True)
class SessionSnapshot:
    """Typed view of a deserialized session snapshot."""

    session_id: str
    child_id: str
    age: int
    initial_level: int
    mode: Mode
    voice: VoiceConfig
    lifecycle: SessionLifecycleConfig
    signals: Mapping[str, Any]
    ladder: Mapping[str, Any]
    topics: Mapping[str, Any]
    pending: Intervention
    away_reprompted: bool
    started_at: float | None
    ended_at: float | None
    ended: bool
    assistant_texts: tuple[str, ...]
    ai_text_by_seq: Mapping[int, str]
    turn_meta: Mapping[int, Mapping[str, object]]
    latency_samples: tuple[float, ...]
    false_interruption_count: int = 0
    barge_in_count: int = 0
    barge_in_response_samples: tuple[float, ...] = ()


def dump_snapshot(
    *,
    session_id: str,
    child_id: str,
    age: int,
    initial_level: int,
    mode: Mode,
    voice: VoiceConfig,
    lifecycle: SessionLifecycleConfig,
    signals: Mapping[str, Any],
    ladder: Mapping[str, Any],
    topics: Mapping[str, Any],
    pending: Intervention,
    away_reprompted: bool,
    started_at: float | None,
    ended_at: float | None,
    ended: bool,
    assistant_texts: list[str],
    ai_text_by_seq: Mapping[int, str],
    turn_meta: Mapping[int, Mapping[str, object]],
    latency_samples: list[float],
    false_interruption_count: int = 0,
    barge_in_count: int = 0,
    barge_in_response_samples: list[float] | None = None,
) -> dict[str, object]:
    """Serialize the whole session into a JSON-serializable snapshot."""
    return {
        "version": STATE_VERSION,
        "session_id": session_id,
        "child_id": child_id,
        "age": age,
        "initial_level": initial_level,
        "mode": mode,
        "voice": {
            "voice_id": voice.voice_id,
            "pitch": voice.pitch,
            "speed_by_level": {
                str(level): speed
                for level, speed in voice.speed_by_level.items()
            },
        },
        "lifecycle": {
            "scaffold_silence_seconds": lifecycle.scaffold_silence_seconds,
            "away_silence_seconds": lifecycle.away_silence_seconds,
        },
        "signals": dict(signals),
        "ladder": dict(ladder),
        "topics": dict(topics),
        "pending": {
            "step": int(pending.step),
            "mode": pending.mode,
            "prompt_hint": pending.prompt_hint,
            "reset_topic": pending.reset_topic,
        },
        "away_reprompted": away_reprompted,
        "session": {
            "started_at": started_at,
            "ended_at": ended_at,
            "ended": ended,
        },
        "assistant_texts": list(assistant_texts),
        "ai_text_by_seq": {
            str(seq): text for seq, text in ai_text_by_seq.items()
        },
        "turn_meta": {
            str(seq): dict(meta) for seq, meta in turn_meta.items()
        },
        "latency_samples": list(latency_samples),
        "false_interruption_count": false_interruption_count,
        "barge_in_count": barge_in_count,
        "barge_in_response_samples": list(barge_in_response_samples or []),
    }


def load_snapshot(data: Mapping[str, Any]) -> SessionSnapshot:
    """Parse and validate a snapshot produced by :func:`dump_snapshot`."""
    if not isinstance(data, Mapping):
        raise TypeError("state must be a mapping")
    if int(data.get("version", 0)) != STATE_VERSION:
        raise ValueError(f"unsupported state version: {data.get('version')!r}")

    voice = data.get("voice", {})
    lifecycle = data.get("lifecycle", {})
    if not isinstance(voice, Mapping) or not isinstance(lifecycle, Mapping):
        raise ValueError("state voice/lifecycle entries must be objects")
    speeds = voice.get("speed_by_level", {})
    if not isinstance(speeds, Mapping):
        raise ValueError("state voice.speed_by_level must be an object")

    signals = data["signals"]
    ladder = data["ladder"]
    topics = data["topics"]
    pending = data.get("pending", {})
    if not all(
        isinstance(item, Mapping) for item in (signals, ladder, topics, pending)
    ):
        raise ValueError("state signal/ladder/topic entries must be objects")

    session = data.get("session", {})
    session_data = session if isinstance(session, Mapping) else {}

    ai_texts = data.get("ai_text_by_seq", {})
    turn_meta = data.get("turn_meta", {})

    return SessionSnapshot(
        session_id=str(data["session_id"]),
        child_id=str(data["child_id"]),
        age=int(data["age"]),
        initial_level=int(data["initial_level"]),
        mode=require_mode(data["mode"]),
        voice=VoiceConfig(
            voice_id=str(voice["voice_id"]),
            pitch=float(voice["pitch"]),
            speed_by_level={
                int(level): float(speed) for level, speed in speeds.items()
            },
        ),
        lifecycle=SessionLifecycleConfig(
            scaffold_silence_seconds=float(
                lifecycle["scaffold_silence_seconds"]
            ),
            away_silence_seconds=float(lifecycle["away_silence_seconds"]),
        ),
        signals=signals,
        ladder=ladder,
        topics=topics,
        pending=Intervention(
            step=LadderStep(int(pending.get("step", 0))),
            mode=require_mode(pending.get("mode", "immersion")),
            prompt_hint=str(pending.get("prompt_hint", "")),
            reset_topic=bool(pending.get("reset_topic", False)),
        ),
        away_reprompted=bool(data.get("away_reprompted", False)),
        started_at=optional_float(session_data.get("started_at")),
        ended_at=optional_float(session_data.get("ended_at")),
        ended=bool(session_data.get("ended", False)),
        assistant_texts=tuple(
            str(text) for text in data.get("assistant_texts", [])
        ),
        ai_text_by_seq=(
            {int(seq): str(text) for seq, text in ai_texts.items()}
            if isinstance(ai_texts, Mapping)
            else {}
        ),
        turn_meta=(
            {
                int(seq): dict(meta)
                for seq, meta in turn_meta.items()
                if isinstance(meta, Mapping)
            }
            if isinstance(turn_meta, Mapping)
            else {}
        ),
        latency_samples=tuple(
            float(value) for value in data.get("latency_samples", [])
        ),
        false_interruption_count=int(data.get("false_interruption_count", 0)),
        barge_in_count=int(data.get("barge_in_count", 0)),
        barge_in_response_samples=tuple(
            float(value)
            for value in data.get("barge_in_response_samples", [])
        ),
    )
