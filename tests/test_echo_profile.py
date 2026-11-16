"""EchoProfile proves the seam swaps business logic with zero gateway edits.

Every test here is audio- and network-free: the profile is loaded through the
same ``AGENT_PROFILE`` import string the gateway uses, then driven by the fake
event source.
"""

from __future__ import annotations

import pytest

from ccmamaenglish.profiles.base import (
    AgentProfile,
    EventName,
    Utterance,
)
from ccmamaenglish.profiles.echo import (
    ECHO_GREETING,
    ECHO_LEVEL,
    ECHO_REPLY,
    EchoProfile,
)
from ccmamaenglish.profiles.loader import load_profile
from tests.support.event_source import FakeGatewayEventSource


def test_echo_profile_loads_from_the_agent_profile_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_PROFILE", "ccmamaenglish.profiles.echo:EchoProfile")

    profile = load_profile()

    assert isinstance(profile, EchoProfile)
    assert isinstance(profile, AgentProfile)


def test_echo_profile_answers_with_a_fixed_short_reply_through_the_seam() -> None:
    profile = EchoProfile()
    source = FakeGatewayEventSource(profile)

    start = source.session_start()
    turn = source.speak(
        "I like dinosaurs.", confidence=0.91, start=10.0, end=11.0
    )
    source.observe_silence(3.0)
    proactive = source.proactive_silence(3.0)
    source.barge_in()
    profile.on_assistant_utterance(ECHO_REPLY)
    profile.record_response_latency(250.0)
    source.session_end()

    assert start.proactive_text == ECHO_GREETING
    assert start.level == ECHO_LEVEL
    assert turn.level == ECHO_LEVEL
    assert turn.mode == "immersion"
    assert ECHO_REPLY in turn.system_prompt
    assert [utterance.transcript for utterance in profile.heard] == [
        "I like dinosaurs."
    ]
    assert proactive is None
    assert profile.assistant_texts == [ECHO_REPLY]
    assert profile.response_latencies == [250.0]
    assert [event.name for event in source.events] == [
        EventName.SESSION_START,
        EventName.UTTERANCE,
        EventName.TURN_END,
        EventName.SILENCE,
        EventName.SILENCE,
        EventName.BARGE_IN,
        EventName.SESSION_END,
    ]


def test_echo_profile_exposes_a_constraint_card_for_every_level() -> None:
    profile = EchoProfile()

    for level in range(1, 6):
        card = profile.get_constraint_card(level)
        assert card.sentence_patterns
        assert card.vocabulary
        assert card.max_sentence_length > 0


@pytest.mark.parametrize("level", [0, 6, -1])
def test_echo_profile_rejects_out_of_range_levels(level: int) -> None:
    with pytest.raises(ValueError):
        EchoProfile().get_constraint_card(level)


def test_echo_profile_records_gateway_notifications_without_side_effects() -> None:
    profile = EchoProfile()

    profile.on_session_start()
    first = profile.on_turn_end()
    second = profile.on_turn_end()
    profile.on_session_end()
    profile.on_session_end()

    assert first == second
    assert isinstance(profile.heard, list)
