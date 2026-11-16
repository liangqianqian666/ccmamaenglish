"""The fake event source drives any AgentProfile without audio or network."""

from __future__ import annotations

from ccmamaenglish.profiles.base import (
    ConstraintCard,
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
        self.seen.append("session_start")
        return self._instruction("LOCAL START")

    def on_utterance(self, utterance: Utterance) -> None:
        self.seen.append(f"utterance:{utterance.transcript}")

    def on_silence(self, duration: float) -> None:
        self.seen.append(f"silence:{duration}")

    def on_barge_in(self) -> None:
        self.seen.append("barge_in")

    def on_turn_end(self) -> TurnInstruction:
        self.seen.append("turn_end")
        return self._instruction("LOCAL TURN")

    def on_session_end(self) -> None:
        self.seen.append("session_end")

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
        "session_start",
        "utterance:hello",
        "turn_end",
        "silence:4.0",
        "barge_in",
        "session_end",
    ]
    assert [event.name for event in source.events] == [
        "session_start",
        "utterance",
        "turn_end",
        "silence",
        "barge_in",
        "session_end",
    ]
    assert source.events[1].utterance == Utterance(
        transcript="hello", confidence=0.5, start=1.0, end=2.0
    )
    assert source.events[3].duration == 4.0
    assert source.instructions == [start, turn]


def test_same_harness_reports_stub_configuration_changes() -> None:
    quiet = FakeGatewayEventSource(StubProfile(system_prompt="QUIET"))
    loud = FakeGatewayEventSource(StubProfile(system_prompt="LOUD"))

    assert quiet.speak("hi", confidence=0.9, start=0.0, end=1.0).system_prompt == (
        "QUIET"
    )
    assert loud.speak("hi", confidence=0.9, start=0.0, end=1.0).system_prompt == (
        "LOUD"
    )
