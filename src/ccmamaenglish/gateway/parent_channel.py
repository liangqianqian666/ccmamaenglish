"""Wire protocol for the Parent Panel data channel (ADR-0005).

The H5 page and the gateway exchange small JSON messages over one LiveKit data
topic: commands and startup telemetry travel H5 -> gateway, transcript lines
and the current level travel gateway -> H5. Malformed or unknown packets parse
to ``None`` so a bad message can never break a session.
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


@dataclass(frozen=True)
class ParentCommand:
    """One parsed command from the Parent Panel."""

    kind: str
    delta: int = 0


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
