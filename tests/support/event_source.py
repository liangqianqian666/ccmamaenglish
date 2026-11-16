"""Reusable fake gateway event source for AgentProfile component tests.

The real gateway is audio- and network-bound. This harness replays the same
synchronous seam calls a gateway makes, records what it sent, and returns the
instructions a profile produced. Tickets 04/06/08/09 reuse it to exercise the
state machine deterministically.
"""

from __future__ import annotations

from dataclasses import dataclass

from ccmamaenglish.profiles.base import (
    AgentProfile,
    EventName,
    TurnInstruction,
    Utterance,
)


@dataclass(frozen=True)
class GatewayEvent:
    """One gateway -> profile event, as replayed by the harness."""

    name: EventName
    utterance: Utterance | None = None
    duration: float | None = None
    instruction: TurnInstruction | None = None


class FakeGatewayEventSource:
    """Drives any :class:`AgentProfile` through a synthetic session."""

    def __init__(self, profile: AgentProfile) -> None:
        self.profile = profile
        self.events: list[GatewayEvent] = []
        self.instructions: list[TurnInstruction] = []

    def session_start(self) -> TurnInstruction:
        instruction = self.profile.on_session_start()
        self.events.append(
            GatewayEvent(EventName.SESSION_START, instruction=instruction)
        )
        self.instructions.append(instruction)
        return instruction

    def speak(
        self,
        transcript: str,
        *,
        confidence: float | None,
        start: float,
        end: float,
    ) -> TurnInstruction:
        """Replay one finalized child turn and return its instruction."""
        utterance = Utterance(
            transcript=transcript, confidence=confidence, start=start, end=end
        )
        self.profile.on_utterance(utterance)
        self.events.append(GatewayEvent(EventName.UTTERANCE, utterance=utterance))
        instruction = self.profile.on_turn_end()
        self.events.append(
            GatewayEvent(EventName.TURN_END, instruction=instruction)
        )
        self.instructions.append(instruction)
        return instruction

    def observe_silence(self, duration: float) -> None:
        """Replay one *observed* gap (classification only, never proactive)."""
        self.profile.observe_silence(duration)
        self.events.append(GatewayEvent(EventName.SILENCE, duration=duration))

    def proactive_silence(self, duration: float) -> TurnInstruction | None:
        """Replay one timer-driven silence and return any proactive instruction.

        The real gateway always acts on a returned instruction; the harness
        records it so tests can assert the profile's proactive decision.
        """
        instruction = self.profile.on_silence(duration)
        self.events.append(
            GatewayEvent(
                EventName.SILENCE,
                duration=duration,
                instruction=instruction,
            )
        )
        if instruction is not None:
            self.instructions.append(instruction)
        return instruction

    # Older component tests called this "silence"; observation is the common
    # case (classification without speaking), so keep the short alias.
    silence = observe_silence

    def barge_in(self) -> None:
        self.profile.on_barge_in()
        self.events.append(GatewayEvent(EventName.BARGE_IN))

    def session_end(self) -> None:
        self.profile.on_session_end()
        self.events.append(GatewayEvent(EventName.SESSION_END))
