"""Parent Panel data channel at the GatewayAgent seam (ADR-0005).

No audio, network or real LiveKit session is involved: the speaker, session
end and publisher callbacks are injected so the tests can see exactly what
the gateway would send and do.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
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
    TranscriptMessage,
    lag_interim_transcript,
    mark_interrupted_transcript,
    parse_parent_command,
    parse_transcript_message,
    transcript_message,
)
from ccmamaenglish.gateway.session_context import SessionContext
from ccmamaenglish.profiles.base import ChildProfileInfo, TurnInstruction, Voice
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import (
    EndRequester,
    FakeEngine,
    RecordingPublisher,
    Speaker,
)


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
        {"type": CHILD_TRANSCRIPT, "text": "I see a cat.", "final": True},
        {"type": ASSISTANT_TRANSCRIPT, "text": "A cat!", "final": True},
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


# ---------------------------------------------------------------------------
# Streaming transcript protocol (spec 0005)
# ---------------------------------------------------------------------------


def test_transcript_message_encodes_final_flag_and_defaults_true() -> None:
    assert transcript_message(CHILD_TRANSCRIPT, "I see", final=False) == {
        "type": CHILD_TRANSCRIPT,
        "text": "I see",
        "final": False,
    }
    assert transcript_message(ASSISTANT_TRANSCRIPT, "Hello!") == {
        "type": ASSISTANT_TRANSCRIPT,
        "text": "Hello!",
        "final": True,
    }


def test_parse_transcript_message_defaults_missing_final_to_true() -> None:
    assert parse_transcript_message(
        json.dumps({"type": CHILD_TRANSCRIPT, "text": "Hi"})
    ) == TranscriptMessage(kind=CHILD_TRANSCRIPT, text="Hi", final=True)
    assert parse_transcript_message(
        json.dumps(
            {"type": ASSISTANT_TRANSCRIPT, "text": "Hello", "final": False}
        )
    ) == TranscriptMessage(
        kind=ASSISTANT_TRANSCRIPT, text="Hello", final=False
    )


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        json.dumps({"type": LEVEL, "level": 2}),
        json.dumps({"type": CHILD_TRANSCRIPT}),
        json.dumps({"type": CHILD_TRANSCRIPT, "text": ""}),
        json.dumps({"type": CHILD_TRANSCRIPT, "text": "hi", "final": "no"}),
    ],
)
def test_parse_transcript_message_ignores_malformed_packets(
    data: bytes | str,
) -> None:
    assert parse_transcript_message(data) is None


def test_interim_transcript_lags_by_two_words() -> None:
    assert lag_interim_transcript("I see a cat") == "I see"
    assert lag_interim_transcript("a cat") == ""
    assert lag_interim_transcript("  one   two three four  ") == "one two"


def test_interrupted_transcript_gets_a_single_ellipsis() -> None:
    assert mark_interrupted_transcript("I see a") == "I see a…"
    assert mark_interrupted_transcript("I see a…") == "I see a…"


# --- gateway event bridge for streaming transcripts -------------------------


def test_proactive_speech_is_published_without_feeding_the_report() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    asyncio.run(agent.on_enter())

    greeting = profile.on_session_start().proactive_text
    assistant_messages = [
        message
        for message in publisher.messages
        if message["type"] == ASSISTANT_TRANSCRIPT
    ]
    assert assistant_messages == [
        {"type": ASSISTANT_TRANSCRIPT, "text": greeting, "final": True}
    ]
    assert profile.assistant_texts == ()
    agent.end_profile_session()
    assert profile.build_parent_report()["turns"] == []


def test_proactive_speech_is_not_mirrored_as_an_interim_tts_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from livekit.agents import Agent, ModelSettings

    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    holder: dict[str, GatewayAgent] = {}

    async def fake_tts_node(
        _agent: Agent, text: AsyncIterator[str], _settings: ModelSettings
    ) -> AsyncIterator[object]:
        async for _chunk in text:
            pass
        if False:  # pragma: no cover - makes this an async generator
            yield None

    monkeypatch.setattr(Agent.default, "tts_node", staticmethod(fake_tts_node))

    class TtsDuringSpeaker:
        """Simulates session.say() routing proactive audio through tts_node."""

        async def __call__(self, text: str) -> None:
            async def chunks() -> AsyncIterator[str]:
                yield text

            async for _ in holder["agent"].tts_node(chunks(), ModelSettings()):
                pass

    agent = _agent(profile, publisher=publisher, speaker=TtsDuringSpeaker())
    holder["agent"] = agent

    asyncio.run(agent.on_enter())

    greeting = profile.on_session_start().proactive_text
    assistant_messages = [
        message
        for message in publisher.messages
        if message["type"] == ASSISTANT_TRANSCRIPT
    ]
    assert assistant_messages == [
        {"type": ASSISTANT_TRANSCRIPT, "text": greeting, "final": True}
    ]


def test_proactive_goodbye_is_published_without_feeding_the_report() -> None:
    publisher = RecordingPublisher()
    speaker = Speaker()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher, speaker=speaker)

    asyncio.run(agent.handle_parent_command(ParentCommand(kind=EXIT)))

    goodbye = speaker.spoken[0]
    assert {
        "type": ASSISTANT_TRANSCRIPT,
        "text": goodbye,
        "final": True,
    } in publisher.messages
    assert profile.assistant_texts == ()


def test_final_asr_sentence_freezes_interim_line_when_turn_text_is_empty() -> None:
    from livekit.agents.voice.events import UserInputTranscribedEvent

    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    agent.on_user_input_transcribed(
        UserInputTranscribedEvent(transcript="I see a cat", is_final=False)
    )
    agent.on_user_input_transcribed(
        UserInputTranscribedEvent(transcript="I see a cat.", is_final=True)
    )
    asyncio.run(
        agent.on_user_turn_completed(
            llm.ChatContext.empty(), _user_message("")
        )
    )

    child = [
        message
        for message in publisher.messages
        if message["type"] == CHILD_TRANSCRIPT
    ]
    assert child == [
        {"type": CHILD_TRANSCRIPT, "text": "I see", "final": False},
        {"type": CHILD_TRANSCRIPT, "text": "I see a cat.", "final": True},
    ]


def test_child_interim_transcript_lags_and_final_replaces_it() -> None:
    from livekit.agents.voice.events import UserInputTranscribedEvent

    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    agent.on_user_input_transcribed(
        UserInputTranscribedEvent(transcript="I see", is_final=False)
    )
    agent.on_user_input_transcribed(
        UserInputTranscribedEvent(transcript="I see a cat", is_final=False)
    )
    agent.on_user_input_transcribed(
        UserInputTranscribedEvent(transcript="I see a cat.", is_final=True)
    )
    asyncio.run(
        agent.on_user_turn_completed(
            llm.ChatContext.empty(), _user_message("I see a cat.")
        )
    )

    child = [
        message
        for message in publisher.messages
        if message["type"] == CHILD_TRANSCRIPT
    ]
    assert child == [
        {"type": CHILD_TRANSCRIPT, "text": "I see", "final": False},
        {"type": CHILD_TRANSCRIPT, "text": "I see a cat.", "final": True},
    ]


def test_assistant_reply_streams_to_tts_and_the_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from livekit.agents import Agent, ModelSettings

    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    async def fake_tts_node(
        _agent: Agent, text: AsyncIterator[str], _settings: ModelSettings
    ) -> AsyncIterator[object]:
        async for _chunk in text:
            pass
        if False:  # pragma: no cover - makes this an async generator
            yield None

    monkeypatch.setattr(Agent.default, "tts_node", staticmethod(fake_tts_node))

    async def chunks() -> AsyncIterator[str]:
        yield "Hello "
        yield "there! How are you?"

    async def run() -> None:
        async for _ in agent.tts_node(chunks(), ModelSettings()):
            pass

    asyncio.run(run())

    streamed = [
        message
        for message in publisher.messages
        if message["type"] == ASSISTANT_TRANSCRIPT
    ]
    assert streamed == [
        {"type": ASSISTANT_TRANSCRIPT, "text": "Hello ", "final": False},
        {"type": ASSISTANT_TRANSCRIPT, "text": "Hello there! ", "final": False},
        {
            "type": ASSISTANT_TRANSCRIPT,
            "text": "Hello there! How are you? ",
            "final": False,
        },
    ]


def test_interrupted_assistant_item_marks_the_final_transcript() -> None:
    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    interrupted = ConversationItemAddedEvent(
        item=llm.ChatMessage(
            role="assistant", content=["I see a"], interrupted=True
        )
    )
    agent.on_conversation_item(interrupted)

    assistant = [
        message
        for message in publisher.messages
        if message["type"] == ASSISTANT_TRANSCRIPT
    ]
    assert assistant == [
        {"type": ASSISTANT_TRANSCRIPT, "text": "I see a…", "final": True}
    ]
    # The report keeps the un-marked text; the ellipsis is display-only.
    assert profile.assistant_texts == ("I see a",)


def test_preemptive_reply_interim_waits_for_the_child_final_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from livekit.agents import Agent, ModelSettings
    from livekit.agents.voice.events import UserStateChangedEvent

    publisher = RecordingPublisher()
    profile = ChildEnglishProfile(initial_level_override=2)
    agent = _agent(profile, publisher=publisher)

    async def fake_tts_node(
        _agent: Agent, text: AsyncIterator[str], _settings: ModelSettings
    ) -> AsyncIterator[object]:
        async for _chunk in text:
            pass
        if False:  # pragma: no cover - makes this an async generator
            yield None

    monkeypatch.setattr(Agent.default, "tts_node", staticmethod(fake_tts_node))

    async def chunks() -> AsyncIterator[str]:
        yield "Yes! "

    async def run() -> None:
        agent.on_user_state_changed(
            UserStateChangedEvent(
                old_state="listening", new_state="speaking", created_at=1.0
            )
        )
        # Preemptive generation runs while the child is still speaking.
        async for _ in agent.tts_node(chunks(), ModelSettings()):
            pass
        await agent.on_user_turn_completed(
            llm.ChatContext.empty(), _user_message("yes")
        )

    asyncio.run(run())

    transcripts = [
        message
        for message in publisher.messages
        if message["type"] in (CHILD_TRANSCRIPT, ASSISTANT_TRANSCRIPT)
    ]
    assert transcripts == [
        {"type": CHILD_TRANSCRIPT, "text": "yes", "final": True},
        {"type": ASSISTANT_TRANSCRIPT, "text": "Yes! ", "final": False},
    ]
