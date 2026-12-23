"""Component tests for the AgentProfile seam.

Everything here is audio-free and network-free: a fake gateway event source
drives profiles synchronously and inspects the instructions they return.
"""

from __future__ import annotations

from ccmamaenglish.profiles.base import EventName, Utterance, Voice
from ccmamaenglish.profiles.stub import StubProfile


def test_event_names_remain_plain_readable_strings() -> None:
    assert EventName.UTTERANCE == "utterance"
    assert str(EventName.UTTERANCE) == "utterance"
    assert f"{EventName.UTTERANCE}" == "utterance"


def test_stub_profile_logs_lifecycle_events_in_order() -> None:
    profile = StubProfile()

    first = profile.on_session_start()
    profile.on_utterance(
        Utterance("I see a cat.", confidence=0.91, start=10.0, end=11.2)
    )
    second = profile.on_turn_end()
    profile.on_silence(3.5)
    profile.on_barge_in()
    profile.on_session_end()

    assert first == second
    assert [event.name for event in profile.events] == [
        EventName.SESSION_START,
        EventName.UTTERANCE,
        EventName.TURN_END,
        EventName.SILENCE,
        EventName.BARGE_IN,
        EventName.SESSION_END,
    ]

    logged = profile.events[1].utterance
    assert logged == Utterance(
        transcript="I see a cat.", confidence=0.91, start=10.0, end=11.2
    )
    assert profile.events[3].duration == 3.5


def test_stub_profile_instruction_follows_configuration() -> None:
    first = StubProfile(system_prompt="Be gentle.")
    second = StubProfile(
        system_prompt="Use two words at most.",
        voice=Voice(voice_id="longanyang", speed=0.6, pitch=1.1),
        level=1,
        mode="scaffolding",
        topic_hint="fruits",
    )

    first_instruction = first.on_session_start()
    second_instruction = second.on_turn_end()

    assert first_instruction.system_prompt == "Be gentle."
    assert second_instruction.system_prompt == "Use two words at most."
    assert second_instruction.voice.voice_id == "longanyang"
    assert second_instruction.voice.speed == 0.6
    assert second_instruction.voice.pitch == 1.1
    assert second_instruction.level == 1
    assert second_instruction.mode == "scaffolding"
    assert second_instruction.topic_hint == "fruits"
    assert first_instruction != second_instruction


def test_optional_capabilities_are_separate_from_the_agent_profile_protocol() -> None:
    from ccmamaenglish.profiles.base import (
        AgentProfile,
        ParentReportAware,
        SessionCapAware,
        SessionCapWarningAware,
        SessionIdentity,
    )
    from ccmamaenglish.profiles.child_english import ChildEnglishProfile

    full = ChildEnglishProfile(initial_level_override=2)
    assert isinstance(full, AgentProfile)
    assert isinstance(full, SessionCapAware)
    assert isinstance(full, SessionCapWarningAware)
    assert isinstance(full, SessionIdentity)
    assert isinstance(full, ParentReportAware)

    stub = StubProfile()
    assert isinstance(stub, AgentProfile)
    assert not isinstance(stub, SessionCapAware)
    assert not isinstance(stub, SessionCapWarningAware)
    assert not isinstance(stub, SessionIdentity)
    assert not isinstance(stub, ParentReportAware)
