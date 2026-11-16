"""The fake event source drives any AgentProfile without audio or network."""

from __future__ import annotations

from ccmamaenglish.profiles.base import (
    ConstraintCard,
    EventName,
    TurnInstruction,
    Utterance,
    Voice,
)
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.event_source import FakeGatewayEventSource


class LocalProfile:
    """A test-local profile proving the harness is implementation-agnostic."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def on_session_start(self) -> TurnInstruction:
        self.seen.append(EventName.SESSION_START)
        return self._instruction("LOCAL START")

    def on_utterance(self, utterance: Utterance) -> None:
        self.seen.append(f"{EventName.UTTERANCE}:{utterance.transcript}")

    def observe_silence(self, duration: float) -> None:
        self.seen.append(f"observe_silence:{duration}")

    def on_silence(self, duration: float) -> TurnInstruction | None:
        self.seen.append(f"{EventName.SILENCE}:{duration}")
        return None

    def on_barge_in(self) -> None:
        self.seen.append(EventName.BARGE_IN)

    def on_turn_end(self) -> TurnInstruction:
        self.seen.append(EventName.TURN_END)
        return self._instruction("LOCAL TURN")

    def on_session_end(self) -> None:
        self.seen.append(EventName.SESSION_END)

    def on_assistant_utterance(self, text: str) -> None:
        self.seen.append(f"assistant:{text}")

    def record_response_latency(self, latency_ms: float) -> None:
        self.seen.append(f"latency:{latency_ms}")

    def get_constraint_card(self, level: int) -> ConstraintCard:
        return ConstraintCard((), (), 0, 1.0)

    @staticmethod
    def _instruction(prompt: str) -> TurnInstruction:
        return TurnInstruction(
            system_prompt=prompt,
            voice=Voice("local-voice", 0.7, 1.0),
            level=3,
            mode="immersion",
        )


def test_harness_drives_a_test_local_profile() -> None:
    profile = LocalProfile()
    source = FakeGatewayEventSource(profile)

    start = source.session_start()
    turn = source.speak("hello", confidence=0.5, start=1.0, end=2.0)
    source.silence(4.0)
    source.barge_in()
    source.session_end()

    assert start.system_prompt == "LOCAL START"
    assert turn.system_prompt == "LOCAL TURN"
    assert profile.seen == [
        EventName.SESSION_START,
        f"{EventName.UTTERANCE}:hello",
        EventName.TURN_END,
        "observe_silence:4.0",
        EventName.BARGE_IN,
        EventName.SESSION_END,
    ]
    assert [event.name for event in source.events] == [
        EventName.SESSION_START,
        EventName.UTTERANCE,
        EventName.TURN_END,
        EventName.SILENCE,
        EventName.BARGE_IN,
        EventName.SESSION_END,
    ]
    assert source.events[1].utterance == Utterance(
        transcript="hello", confidence=0.5, start=1.0, end=2.0
    )
    assert source.events[3].duration == 4.0
    assert source.instructions == [start, turn]


class ProactiveProfile(LocalProfile):
    """A profile that answers an observed silence with proactive speech."""

    def on_silence(self, duration: float) -> TurnInstruction | None:
        super().on_silence(duration)
        return self._instruction("PROACTIVE")


def test_harness_records_proactive_instructions_returned_by_silence() -> None:
    profile = ProactiveProfile()
    source = FakeGatewayEventSource(profile)

    instruction = source.proactive_silence(30.0)

    assert instruction is not None
    assert instruction.system_prompt == "PROACTIVE"
    assert source.events[-1].instruction is instruction
    assert source.instructions == [instruction]


def test_same_harness_reports_stub_configuration_changes() -> None:
    quiet = FakeGatewayEventSource(StubProfile(system_prompt="QUIET"))
    loud = FakeGatewayEventSource(StubProfile(system_prompt="LOUD"))

    assert quiet.speak("hi", confidence=0.9, start=0.0, end=1.0).system_prompt == (
        "QUIET"
    )
    assert loud.speak("hi", confidence=0.9, start=0.0, end=1.0).system_prompt == (
        "LOUD"
    )
