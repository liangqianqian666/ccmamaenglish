"""A minimal concrete AgentProfile used to demonstrate the seam live.

``EchoProfile`` is intentionally trivial: one fixed short reply, a fixed
greeting, and no topic/level state. It exists to prove that business logic can
be swapped with an import string alone::

    AGENT_PROFILE=ccmamaenglish.profiles.echo:EchoProfile

The gateway, LiveKit pipeline, constraint guard, TTFT metrics and parent-report
seam all stay exactly as they are for the real ``ChildEnglishProfile``.
"""

from __future__ import annotations

from .base import (
    ConstraintCard,
    EventName,
    TurnInstruction,
    Utterance,
    validate_level,
)
from .child_english.voice_config import DEFAULT_VOICE_CONFIG

ECHO_LEVEL = 1
ECHO_REPLY = "Echo! I heard you."
ECHO_GREETING = "Hi! Echo here."
ECHO_SYSTEM_PROMPT = (
    "You are Echo, a minimal seam demo. Reply with exactly one short "
    f"English sentence: {ECHO_REPLY}"
)
ECHO_CARD = ConstraintCard(
    sentence_patterns=("I heard you.",),
    vocabulary=("echo", "heard", "you"),
    max_sentence_length=4,
    speed=0.8,
)
# Use the same neutral voice configuration as the real profile instead of a
# hard-coded id; the seam demo then reflects the deploy-time voice.
ECHO_VOICE = DEFAULT_VOICE_CONFIG.voice_for_level(ECHO_LEVEL, ECHO_CARD.speed)


class EchoProfile:
    """A fixed-reply profile that implements the full current seam."""

    def __init__(self) -> None:
        self.heard: list[Utterance] = []
        self.assistant_texts: list[str] = []
        self.response_latencies: list[float] = []
        self.events: list[EventName] = []
        self._instruction = TurnInstruction(
            system_prompt=ECHO_SYSTEM_PROMPT,
            voice=ECHO_VOICE,
            level=ECHO_LEVEL,
            mode="immersion",
        )

    @property
    def instruction(self) -> TurnInstruction:
        return self._instruction

    def on_session_start(self) -> TurnInstruction:
        self.events.append(EventName.SESSION_START)
        return TurnInstruction(
            system_prompt=self._instruction.system_prompt,
            voice=self._instruction.voice,
            level=self._instruction.level,
            mode=self._instruction.mode,
            proactive_text=ECHO_GREETING,
        )

    def on_utterance(self, utterance: Utterance) -> None:
        self.events.append(EventName.UTTERANCE)
        self.heard.append(utterance)

    def observe_silence(self, duration: float) -> None:
        self.events.append(EventName.SILENCE)

    def on_silence(self, duration: float) -> TurnInstruction | None:
        self.events.append(EventName.SILENCE)
        return None

    def on_barge_in(self) -> None:
        self.events.append(EventName.BARGE_IN)

    def on_turn_end(self) -> TurnInstruction:
        self.events.append(EventName.TURN_END)
        return self._instruction

    def on_session_end(self) -> None:
        self.events.append(EventName.SESSION_END)

    def on_assistant_utterance(self, text: str) -> None:
        if text.strip():
            self.assistant_texts.append(text.strip())

    def record_response_latency(self, latency_ms: float) -> None:
        if isinstance(latency_ms, bool) or not isinstance(latency_ms, (int, float)):
            raise TypeError("latency_ms must be a number")
        if latency_ms < 0:
            raise ValueError("latency_ms must not be negative")
        self.response_latencies.append(float(latency_ms))

    def get_constraint_card(self, level: int) -> ConstraintCard:
        validate_level(level)
        return ECHO_CARD
