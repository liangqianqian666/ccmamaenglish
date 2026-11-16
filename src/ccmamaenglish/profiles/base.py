"""The AgentProfile seam: events in, per-turn instruction out.

The interface is deliberately synchronous and pure. The gateway owns asyncio
and all I/O; profiles only consume events and return data. That keeps the seam
deterministic and lets the fake event source test harness run without audio or
network access.

Lifecycle events that produce a new instruction (``on_session_start`` and
``on_turn_end``) return a :class:`TurnInstruction`. The remaining events are
notifications and return ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

Mode = Literal["immersion", "scaffolding"]


@dataclass(frozen=True)
class Utterance:
    """One finalized child utterance, as observed by the gateway.

    ``confidence`` mirrors the ASR plugin's ``transcript_confidence`` and may be
    ``None`` when the provider does not report one. ``start`` and ``end`` are
    wall-clock seconds (``time.time()``).
    """

    transcript: str
    confidence: float | None
    start: float
    end: float


@dataclass(frozen=True)
class Voice:
    """Voice selection applied to the text-to-speech engine."""

    voice_id: str
    speed: float = 1.0
    pitch: float = 1.0


@dataclass(frozen=True)
class TurnInstruction:
    """Everything the gateway needs to act on one turn.

    The gateway applies ``system_prompt`` to the LiveKit agent and routes
    synthesis through the TTS engine selected by ``voice``.
    """

    system_prompt: str
    voice: Voice
    level: int
    mode: Mode
    topic_hint: str = ""


@dataclass(frozen=True)
class ConstraintCard:
    """Static i+1 constraints for one level.

    Consumed by the gateway-side validator in a later ticket. The gateway only
    reads cards through :meth:`AgentProfile.get_constraint_card`.
    """

    sentence_patterns: tuple[str, ...]
    vocabulary: tuple[str, ...]
    max_sentence_length: int
    speed: float


@runtime_checkable
class AgentProfile(Protocol):
    """Dependency-inverted business plugin used by the voice gateway."""

    def on_session_start(self) -> TurnInstruction:
        """A session is starting; return the initial turn instruction."""
        ...

    def on_utterance(self, utterance: Utterance) -> None:
        """A child utterance was finalized."""
        ...

    def on_silence(self, duration: float) -> None:
        """The child has been silent for ``duration`` seconds."""
        ...

    def on_barge_in(self) -> None:
        """The child interrupted the agent while it was speaking."""
        ...

    def on_turn_end(self) -> TurnInstruction:
        """The child's turn ended; return the instruction for the next reply."""
        ...

    def on_session_end(self) -> None:
        """The session is over; flush or persist any profile state."""
        ...

    def get_constraint_card(self, level: int) -> ConstraintCard:
        """Return the static constraint card for level 1-5."""
        ...
