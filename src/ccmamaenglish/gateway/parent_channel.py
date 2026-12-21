"""Wire protocol for the Parent Panel data channel (ADR-0005).

The H5 page and the gateway exchange small JSON messages over one LiveKit data
topic: commands and startup telemetry travel H5 -> gateway, transcript lines
and the current level travel gateway -> H5. Malformed or unknown packets parse
to ``None`` so a bad message can never break a session.

Transcript messages are streaming-aware (spec 0005): both ``child_transcript``
and ``assistant_transcript`` carry ``{"type", "text", "final"}``. ``final``
defaults to ``true`` when absent so messages from spec 0004 still parse; the
gateway always encodes it explicitly. Interrupted assistant lines arrive as
``final=true`` with a trailing ``…`` already appended.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

PARENT_TOPIC = "cc-parent"

#: H5 -> gateway
LEVEL_ADJUST = "parent.level_adjust"
EXIT = "parent.exit"
TELEMETRY = "cc.telemetry"

#: Upper bound for client-supplied startup spans in one telemetry packet.
MAX_TELEMETRY_SPANS = 32

#: gateway -> H5
LEVEL = "level"
CHILD_TRANSCRIPT = "child_transcript"
ASSISTANT_TRANSCRIPT = "assistant_transcript"
CHILD_NAME = "child_name"

#: How many trailing words an interim child transcript holds back so the
#: displayed line does not jump as ASR revises its tail (spec 0005).
TRANSCRIPT_WORD_LAG = 2

#: Display marker appended to an assistant line cut short by a barge-in.
INTERRUPTED_MARK = "…"


@dataclass(frozen=True)
class ParentCommand:
    """One parsed command from the Parent Panel."""

    kind: str
    delta: int = 0


@dataclass(frozen=True)
class TranscriptMessage:
    """One parsed gateway -> H5 transcript message."""

    kind: str
    text: str
    final: bool = True


def transcript_message(
    kind: str, text: str, *, final: bool = True
) -> dict[str, object]:
    """Build one gateway -> H5 transcript payload with an explicit ``final``."""
    return {"type": kind, "text": text, "final": final}


def parse_transcript_message(data: bytes | str) -> TranscriptMessage | None:
    """Parse one transcript packet; a missing ``final`` means final (0004)."""
    try:
        raw = json.loads(data)
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if kind not in (CHILD_TRANSCRIPT, ASSISTANT_TRANSCRIPT):
        return None
    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    final = raw.get("final", True)
    if not isinstance(final, bool):
        return None
    return TranscriptMessage(kind=kind, text=text, final=final)


def lag_interim_transcript(
    text: str, *, lag_words: int = TRANSCRIPT_WORD_LAG
) -> str:
    """Drop the trailing ``lag_words`` words from an interim transcript."""
    words = text.split()
    if lag_words <= 0:
        return " ".join(words)
    if len(words) <= lag_words:
        return ""
    return " ".join(words[:-lag_words])


def mark_interrupted_transcript(text: str) -> str:
    """Append the barge-in marker once, so the cut-off line reads as cut off."""
    cleaned = text.strip()
    if not cleaned:
        return cleaned
    if cleaned.endswith((INTERRUPTED_MARK, "...")):
        return cleaned
    return cleaned + INTERRUPTED_MARK


@dataclass(frozen=True)
class TelemetrySpan:
    """One client-recorded startup span: a name and a duration in ms."""

    name: str
    duration_ms: float


@dataclass(frozen=True)
class ClientTelemetry:
    """Client startup spans received over the cc-parent data channel."""

    spans: tuple[TelemetrySpan, ...]


def parse_parent_command(data: bytes | str) -> ParentCommand | None:
    """Parse one incoming data packet; ``None`` for anything invalid."""
    try:
        raw = json.loads(data)
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if kind == EXIT:
        return ParentCommand(kind=EXIT)
    if kind == LEVEL_ADJUST:
        delta = raw.get("delta")
        # The wire contract is one rung at a time: +1 or -1 (ADR-0004).
        if delta not in (1, -1) or isinstance(delta, bool):
            return None
        return ParentCommand(kind=LEVEL_ADJUST, delta=delta)
    return None


def parse_client_telemetry(data: bytes | str) -> ClientTelemetry | None:
    """Parse one ``cc.telemetry`` packet; invalid spans are dropped.

    ``None`` means the packet is not telemetry or carries no usable span, so
    a malformed message can never break a session (ADR-0008).
    """
    try:
        raw = json.loads(data)
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("type") != TELEMETRY:
        return None
    raw_spans = raw.get("spans")
    if not isinstance(raw_spans, list):
        return None
    spans: list[TelemetrySpan] = []
    for entry in raw_spans[:MAX_TELEMETRY_SPANS]:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        duration = entry.get("duration_ms")
        if not isinstance(name, str) or not name.strip():
            continue
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            continue
        value = float(duration)
        if not math.isfinite(value) or value < 0:
            continue
        spans.append(TelemetrySpan(name=name.strip(), duration_ms=value))
    if not spans:
        return None
    return ClientTelemetry(spans=tuple(spans))


def encode_message(payload: dict[str, object]) -> bytes:
    """Encode one gateway -> H5 payload as UTF-8 JSON bytes."""
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")
