"""Parent Panel data channel at the GatewayAgent seam (ADR-0005).

No audio, network or real LiveKit session is involved: the speaker, session
end and publisher callbacks are injected so the tests can see exactly what
the gateway would send and do.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from livekit.agents import llm
from livekit.agents.voice import ConversationItemAddedEvent

from ccmamaenglish.gateway import parent_channel
from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.gateway.parent_channel import (
    ASSISTANT_TRANSCRIPT,
    CHILD_NAME,
    CHILD_TRANSCRIPT,
    EXIT,
    LEVEL,
    LEVEL_ADJUST,
    ParentCommand,
    parse_parent_command,
)
from ccmamaenglish.gateway.session_context import SessionContext
from ccmamaenglish.profiles.base import ChildProfileInfo, TurnInstruction, Voice
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import FakeEngine


class RecordingPublisher:
    """Captures every payload the gateway sends to the Parent Panel."""

    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def __call__(self, payload: dict[str, object]) -> None:
        self.messages.append(payload)


class Speaker:
    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def __call__(self, text: str) -> None:
        self.spoken.append(text)


class EndRequester:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1


def _agent(
    profile: Any,
    *,
    publisher: Any = None,
    speaker: Speaker | None = None,
    end_requester: EndRequester | None = None,
    session_context: SessionContext | None = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=speaker or Speaker(),
        request_session_end=end_requester or EndRequester(),
        publisher=publisher or RecordingPublisher(),
        session_context=session_context,
        clock=lambda: 100.0,
    )


def _user_message(text: str) -> llm.ChatMessage:
    return llm.ChatMessage(role="user", content=[text], transcript_confidence=0.9)


def _assistant_message(text: str) -> ConversationItemAddedEvent:
    return ConversationItemAddedEvent(
        item=llm.ChatMessage(role="assistant", content=[text])
    )


def test_parse_parent_command_accepts_level_adjust_and_exit() -> None:
    assert parse_parent_command(
        json.dumps({"type": LEVEL_ADJUST, "delta": 1}).encode()
    ) == ParentCommand(kind=LEVEL_ADJUST, delta=1)
    assert parse_parent_command(
        json.dumps({"type": LEVEL_ADJUST, "delta": -1})
    ) == ParentCommand(kind=LEVEL_ADJUST, delta=-1)
    assert parse_parent_command(
        json.dumps({"type": EXIT}).encode()
    ) == ParentCommand(kind=EXIT)


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"[]",
        b"null",
        b"{}",
        json.dumps({"type": "nope"}).encode(),
        json.dumps({"type": LEVEL_ADJUST}).encode(),
        json.dumps({"type": LEVEL_ADJUST, "delta": 0}).encode(),
        json.dumps({"type": LEVEL_ADJUST, "delta": 2}).encode(),
        json.dumps({"type": LEVEL_ADJUST, "delta": "1"}).encode(),
        json.dumps({"type": LEVEL_ADJUST, "delta": True}).encode(),
    ],
)
def test_parse_parent_command_ignores_malformed_and_unknown(data: bytes) -> None:
    assert parse_parent_command(data) is None


def test_parent_level_adjust_applies_the_new_instruction_and_publishes_level() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    asyncio.run(
        agent.handle_parent_command(
            ParentCommand(kind=LEVEL_ADJUST, delta=1)
        )
    )

    assert profile.level == 3
    assert agent.current_instruction.level == 3
    assert "Level 3" in (agent.instructions or "")
    assert publisher.messages == [{"type": LEVEL, "level": 3}]


def test_parent_level_at_the_cap_publishes_the_unchanged_level() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=5)
    agent = _agent(profile, publisher=publisher)

    asyncio.run(
        agent.handle_parent_command(
            ParentCommand(kind=LEVEL_ADJUST, delta=1)
        )
    )

    assert profile.level == 5
    assert publisher.messages == [{"type": LEVEL, "level": 5}]


def test_parent_exit_speaks_goodbye_ends_once_and_records_parent_exit() -> None:
    publisher = RecordingPublisher()
    speaker = Speaker()
    end_requester = EndRequester()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(
        profile,
        publisher=publisher,
        speaker=speaker,
        end_requester=end_requester,
    )

    asyncio.run(agent.handle_parent_command(ParentCommand(kind=EXIT)))
    # A second exit (e.g. a double tap) must be a no-op.
    asyncio.run(agent.handle_parent_command(ParentCommand(kind=EXIT)))

    assert len(speaker.spoken) == 1
    assert "Bye" in speaker.spoken[0] or "Goodbye" in speaker.spoken[0]
    assert end_requester.calls == 1
    assert agent.session_ending is True
    assert agent.build_usage_record()["end_reason"] == "parent_exit"


def test_concurrent_parent_exit_paths_speak_and_end_only_once() -> None:
    class SlowSpeaker:
        def __init__(self) -> None:
            self.spoken: list[str] = []
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def __call__(self, text: str) -> None:
            self.spoken.append(text)
            self.started.set()
            await self.release.wait()

    async def run() -> tuple[SlowSpeaker, EndRequester, GatewayAgent]:
        speaker = SlowSpeaker()
        end_requester = EndRequester()
        profile = ChildEnglishProfile(initial_level_override=2)
        agent = _agent(
            profile,
            speaker=speaker,  # type: ignore[arg-type]
            end_requester=end_requester,
        )
        first = asyncio.create_task(
            agent.handle_parent_command(ParentCommand(kind=EXIT))
        )
        await speaker.started.wait()
        # While the goodbye is still being spoken, a second exit arrives.
        second = asyncio.create_task(
            agent.handle_parent_command(ParentCommand(kind=EXIT))
        )
        await asyncio.sleep(0)
        speaker.release.set()
        await asyncio.gather(first, second)
        return speaker, end_requester, agent

    speaker, end_requester, agent = asyncio.run(run())

    assert len(speaker.spoken) == 1
    assert end_requester.calls == 1
    assert agent.build_usage_record()["end_reason"] == "parent_exit"


def test_parent_commands_are_ignored_for_profiles_without_parent_commands() -> None:
    publisher = RecordingPublisher()
    speaker = Speaker()
    end_requester = EndRequester()
    profile = StubProfile()
    agent = _agent(
        profile,
        publisher=publisher,
        speaker=speaker,
        end_requester=end_requester,
    )

    asyncio.run(
        agent.handle_parent_command(
            ParentCommand(kind=LEVEL_ADJUST, delta=1)
        )
    )
    asyncio.run(agent.handle_parent_command(ParentCommand(kind=EXIT)))

    assert publisher.messages == []
    assert speaker.spoken == []
    assert end_requester.calls == 0
    assert agent.session_ending is False


def test_on_parent_data_schedules_the_command_when_a_loop_is_running() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    async def run() -> None:
        agent.on_parent_data(
            json.dumps({"type": LEVEL_ADJUST, "delta": -1}).encode()
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(run())

    assert profile.level == 1
    assert publisher.messages == [{"type": LEVEL, "level": 1}]


def test_on_parent_data_ignores_malformed_data_without_a_running_loop() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    agent.on_parent_data(b"not json")
    agent.on_parent_data(json.dumps({"type": EXIT}).encode())

    assert profile.level == 2
    assert publisher.messages == []


def test_on_enter_publishes_the_current_level() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    asyncio.run(agent.on_enter())

    assert {"type": LEVEL, "level": 2} in publisher.messages


def test_on_enter_publishes_the_child_name_when_the_session_context_has_one() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(
        profile,
        publisher=publisher,
        session_context=SessionContext(child=ChildProfileInfo(name="Mia")),
    )

    asyncio.run(agent.on_enter())

    assert {"type": CHILD_NAME, "name": "Mia"} in publisher.messages


def test_on_enter_does_not_publish_a_child_name_in_local_mode() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    asyncio.run(agent.on_enter())

    assert all(message["type"] != CHILD_NAME for message in publisher.messages)


def test_child_and_assistant_transcripts_are_published_in_order() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    async def run() -> None:
        await agent.on_user_turn_completed(
            llm.ChatContext.empty(), _user_message("I see a cat.")
        )
        agent.on_conversation_item(_assistant_message("A cat!"))

    asyncio.run(run())

    transcripts = [
        message
        for message in publisher.messages
        if message["type"] in (CHILD_TRANSCRIPT, ASSISTANT_TRANSCRIPT)
    ]
    assert transcripts == [
        {"type": CHILD_TRANSCRIPT, "text": "I see a cat."},
        {"type": ASSISTANT_TRANSCRIPT, "text": "A cat!"},
    ]


def test_publish_failure_never_breaks_the_session() -> None:
    def broken_publisher(payload: dict[str, object]) -> None:
        raise RuntimeError("room is gone")

    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=broken_publisher)

    async def run() -> None:
        await agent.on_enter()
        await agent.on_user_turn_completed(
            llm.ChatContext.empty(), _user_message("I see a cat.")
        )
        agent.on_conversation_item(_assistant_message("A cat!"))

    asyncio.run(run())

    assert len(profile.turns) == 1


def test_parent_channel_topic_and_message_types_are_stable() -> None:
    assert parent_channel.PARENT_TOPIC == "cc-parent"
    assert LEVEL_ADJUST == "parent.level_adjust"
    assert EXIT == "parent.exit"
    assert LEVEL == "level"
    assert CHILD_TRANSCRIPT == "child_transcript"
    assert ASSISTANT_TRANSCRIPT == "assistant_transcript"
    assert CHILD_NAME == "child_name"


def test_end_reason_constants_include_parent_exit() -> None:
    from ccmamaenglish.gateway.usage import END_PARENT_EXIT, END_REASONS

    assert END_PARENT_EXIT == "parent_exit"
    assert END_REASONS == (
        "completed",
        "away_goodbye",
        "session_cap",
        "parent_exit",
        "error",
    )
