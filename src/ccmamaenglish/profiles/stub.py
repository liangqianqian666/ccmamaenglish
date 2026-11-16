"""A fixed-response profile used until the real child-english state machine lands.

``StubProfile`` exists to prove the seam: it logs every gateway event and
returns a fixed :class:`TurnInstruction` assembled from constructor
configuration. Changing that configuration changes the instruction without any
gateway change at all.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass

from .base import (
    ConstraintCard,
    EventName,
    Mode,
    TurnInstruction,
    Utterance,
    Voice,
    validate_level,
)

logger = logging.getLogger(__name__)

DEFAULT_SYSTEM_PROMPT = (
    "You are CC Mama, a warm English teacher for a young child. "
    "Speak slowly and use one short, simple English sentence."
)
DEFAULT_VOICE = Voice(voice_id="longanyang", speed=0.8, pitch=1.0)

# Placeholder cards: ticket 04 replaces these with the real ChildEnglishProfile
# data. They only need the four fields the seam promises.
DEFAULT_CONSTRAINT_CARDS: dict[int, ConstraintCard] = {
    1: ConstraintCard(
        sentence_patterns=(
            "It's a [n].",
            "Is it [color/size]?",
            "Do you like [n]?",
        ),
        vocabulary=("apple", "banana", "red", "blue", "big", "small"),
        max_sentence_length=4,
        speed=0.65,
    ),
    2: ConstraintCard(
        sentence_patterns=(
            "It's a [n].",
            "I see a [n].",
            "[animal] says ...",
        ),
        vocabulary=(
            "cat",
            "dog",
            "bird",
            "apple",
            "banana",
            "hand",
            "foot",
        ),
        max_sentence_length=6,
        speed=0.75,
    ),
    3: ConstraintCard(
        sentence_patterns=(
            "Where is the [n]?",
            "Who is [n]?",
            "I see a [n].",
        ),
        vocabulary=("run", "jump", "under", "on", "in", "where", "who"),
        max_sentence_length=10,
        speed=0.8,
    ),
    4: ConstraintCard(
        sentence_patterns=(
            "I like [n] because ...",
            "[subject] and [subject] are ...",
            "Where is the [n]?",
        ),
        vocabulary=("morning", "night", "happy", "sad", "because", "and"),
        max_sentence_length=14,
        speed=0.9,
    ),
    5: ConstraintCard(
        sentence_patterns=(
            "I went to [place] yesterday.",
            "I will [action] tomorrow.",
            "I like [n] because ...",
        ),
        vocabulary=("yesterday", "tomorrow", "played", "will", "went", "because"),
        max_sentence_length=20,
        speed=1.0,
    ),
}


@dataclass(frozen=True)
class EventLogEntry:
    """One profile event, retained for assertions and troubleshooting."""

    name: EventName
    utterance: Utterance | None = None
    duration: float | None = None


class StubProfile:
    """Fixed instruction plus a complete event log."""

    def __init__(
        self,
        *,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        voice: Voice = DEFAULT_VOICE,
        level: int = 2,
        mode: Mode = "immersion",
        topic_hint: str = "",
        constraint_cards: Mapping[int, ConstraintCard] | None = None,
    ) -> None:
        self._instruction = TurnInstruction(
            system_prompt=system_prompt,
            voice=voice,
            level=level,
            mode=mode,
            topic_hint=topic_hint,
        )
        self._cards: dict[int, ConstraintCard] = (
            dict(DEFAULT_CONSTRAINT_CARDS)
            if constraint_cards is None
            else dict(constraint_cards)
        )
        self.events: list[EventLogEntry] = []
        self.assistant_texts: list[str] = []
        self.response_latencies: list[float] = []

    @property
    def instruction(self) -> TurnInstruction:
        return self._instruction

    def on_session_start(self) -> TurnInstruction:
        self._record(EventLogEntry(EventName.SESSION_START))
        return self._instruction

    def on_utterance(self, utterance: Utterance) -> None:
        self._record(EventLogEntry(EventName.UTTERANCE, utterance=utterance))

    def observe_silence(self, duration: float) -> None:
        self._record(EventLogEntry(EventName.SILENCE, duration=duration))

    def on_silence(self, duration: float) -> TurnInstruction | None:
        self._record(EventLogEntry(EventName.SILENCE, duration=duration))
        return None

    def on_barge_in(self) -> None:
        self._record(EventLogEntry(EventName.BARGE_IN))

    def on_turn_end(self) -> TurnInstruction:
        self._record(EventLogEntry(EventName.TURN_END))
        return self._instruction

    def on_session_end(self) -> None:
        self._record(EventLogEntry(EventName.SESSION_END))

    def on_assistant_utterance(self, text: str) -> None:
        self.assistant_texts.append(text)
        logger.info("stub profile assistant utterance: %r", text)

    def record_response_latency(self, latency_ms: float) -> None:
        self.response_latencies.append(latency_ms)
        logger.info("stub profile response latency: %sms", latency_ms)

    def get_constraint_card(self, level: int) -> ConstraintCard:
        validate_level(level)
        try:
            return self._cards[level]
        except KeyError:
            levels = ", ".join(str(key) for key in sorted(self._cards))
            raise ValueError(f"level must be one of {levels}, got {level}") from None

    def _record(self, entry: EventLogEntry) -> None:
        self.events.append(entry)
        logger.info("stub profile event: %s", entry)
