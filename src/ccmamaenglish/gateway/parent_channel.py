"""Wire protocol for the Parent Panel data channel (ADR-0005).

The H5 page and the gateway exchange small JSON messages over one LiveKit data
topic: commands travel H5 -> gateway, transcript lines and the current level
travel gateway -> H5. Malformed or unknown packets parse to ``None`` so a bad
message can never break a session.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

PARENT_TOPIC = "cc-parent"

#: H5 -> gateway
LEVEL_ADJUST = "parent.level_adjust"
EXIT = "parent.exit"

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


def encode_message(payload: dict[str, object]) -> bytes:
    """Encode one gateway -> H5 payload as UTF-8 JSON bytes."""
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")
