"""The AgentProfile seam: events in, per-turn instruction out.

The interface is deliberately synchronous and pure. The gateway owns asyncio
and all I/O; profiles only consume events and return data. That keeps the seam
deterministic and lets the fake event source test harness run without audio or
network access.

Lifecycle events that produce a new instruction (``on_session_start`` and
``on_turn_end``) return a :class:`TurnInstruction`. ``on_silence`` may also
return one: a returned instruction means proactive speech the gateway should
say without waiting for a child turn (a scaffold prompt, a re-prompt, or a
goodbye). The remaining events are notifications and return ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol, runtime_checkable

Mode = Literal["immersion", "scaffolding"]


class EventName(str, Enum):
    """The six gateway -> profile event names.

    A ``str`` mixin keeps the enum usable anywhere a string is expected (log
    output, dictionaries, comparisons) while giving the seam one shared,
    typo-proof vocabulary. ``__str__`` keeps log lines readable on Python 3.10,
    where ``str(EventName.UTTERANCE)`` would otherwise render as
    ``EventName.UTTERANCE``.
    """

    SESSION_START = "session_start"
    UTTERANCE = "utterance"
    SILENCE = "silence"
    BARGE_IN = "barge_in"
    TURN_END = "turn_end"
    SESSION_END = "session_end"

    def __str__(self) -> str:
        return self.value


MIN_LEVEL = 1
MAX_LEVEL = 5


def validate_level(level: int) -> None:
    """Validate a level is an integer in the supported 1-5 range.

    ``bool`` is rejected explicitly because it is an ``int`` subclass in Python.
    Profiles use this so every implementation shares one definition of a valid
    level.
    """
    if isinstance(level, bool) or not isinstance(level, int):
        raise TypeError(f"level must be an int, got {type(level).__name__}")
    if not MIN_LEVEL <= level <= MAX_LEVEL:
        raise ValueError(
            f"level must be between {MIN_LEVEL} and {MAX_LEVEL}, got {level}"
        )


@dataclass(frozen=True)
class Utterance:
    """One finalized child utterance, as observed by the gateway.

    ``confidence`` mirrors the ASR plugin's ``transcript_confidence`` and is
    ``None`` when the provider does not report one, including providers that
    emit a non-positive placeholder such as ``0.0``. ``start`` and ``end`` are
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
    synthesis through the TTS engine selected by ``voice``. ``proactive_text``
    is fixed text to say immediately, without waiting for a child turn; it is
    empty for ordinary turns. ``end_session`` means the proactive text is a
    goodbye and the gateway should close the session after saying it.

    Both fields default to the previous no-op behavior, so every existing
    construction and equality check keeps working unchanged.
    """

    system_prompt: str
    voice: Voice
    level: int
    mode: Mode
    topic_hint: str = ""
    proactive_text: str = ""
    end_session: bool = False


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

    def on_silence(self, duration: float) -> TurnInstruction | None:
        """The child has been silent for ``duration`` seconds.

        Return a :class:`TurnInstruction` when the profile wants the gateway to
        speak ``proactive_text`` without a child turn (a scaffold prompt, a
        re-prompt, or a goodbye with ``end_session=True``). Return ``None`` for
        a silence that should only be observed, not acted on.
        """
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
