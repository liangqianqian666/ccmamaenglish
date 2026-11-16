"""Gateway agent behavior at the seam, exercised without audio or network."""

from __future__ import annotations

import asyncio

from livekit.agents import llm

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.profiles.base import Voice
from ccmamaenglish.profiles.stub import StubProfile


class FakeEngine:
    def __init__(self, voice: Voice) -> None:
        self.voice = voice

    async def aclose(self) -> None:
        pass


def _cache() -> TtsEngineCache:
    return TtsEngineCache(lambda voice: FakeEngine(voice))


def test_agent_starts_with_the_profile_instruction() -> None:
    profile = StubProfile(system_prompt="START PROMPT")
    instruction = profile.on_session_start()

    agent = GatewayAgent(
        profile=profile,
        instruction=instruction,
        engine_cache=_cache(),
    )

    assert agent.instructions == "START PROMPT"
    assert agent.current_instruction == instruction


def test_completed_user_turn_forwards_utterance_and_applies_new_instruction() -> None:
    profile = StubProfile(system_prompt="FIRST")
    agent = GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=_cache(),
    )

    message = llm.ChatMessage(
        role="user",
        content=["I see a cat."],
        transcript_confidence=0.93,
    )
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )

    utterance = profile.events[1]
    assert utterance.name == "utterance"
    assert utterance.transcript == "I see a cat."
    assert utterance.confidence == 0.93
    assert utterance.start is not None
    assert utterance.end is not None
    assert utterance.end >= utterance.start
    assert [event.name for event in profile.events] == [
        "session_start",
        "utterance",
        "turn_end",
    ]
    assert agent.instructions == "FIRST"
    assert agent.current_instruction == profile.instruction


def test_applying_instruction_changes_prompt_and_voice_without_restart() -> None:
    profile = StubProfile(system_prompt="OLD")
    agent = GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=_cache(),
    )

    new_instruction = profile.instruction.__class__(
        system_prompt="NEW",
        voice=Voice("other-voice", speed=0.6, pitch=1.1),
        level=1,
        mode="scaffolding",
        topic_hint="colors",
    )
    asyncio.run(agent.apply_instruction(new_instruction))

    assert agent.instructions == "NEW"
    assert agent.current_instruction == new_instruction
    assert agent.tts.voice == Voice("other-voice", speed=0.6, pitch=1.1)
