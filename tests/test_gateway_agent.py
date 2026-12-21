"""Gateway agent behavior at the seam, exercised without audio or network."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable

from livekit.agents import ModelSettings, llm
from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    UserStateChangedEvent,
)

from ccmamaenglish.gateway.main import (
    GatewayAgent,
    TtsEngineCache,
    build_stt_options,
    build_turn_handling,
    build_vad_options,
)
from ccmamaenglish.profiles.base import EventName, TurnInstruction, Voice
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import FakeEngine


class RecordingEngineCache:
    """A cache that records which voice it was asked to select."""

    def __init__(self) -> None:
        self.voices: list[Voice] = []

    def get(self, voice: Voice) -> FakeEngine:
        self.voices.append(voice)
        return FakeEngine(voice)

    async def aclose(self) -> None:
        pass


def _cache() -> TtsEngineCache:
    return TtsEngineCache(lambda voice: FakeEngine(voice))


def _agent(
    profile: StubProfile,
    *,
    engine_cache: TtsEngineCache | None = None,
    agent_is_speaking: Callable[[], bool] | None = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=engine_cache or _cache(),
        agent_is_speaking=agent_is_speaking,
    )


def _state(old: str, new: str, *, at: float) -> UserStateChangedEvent:
    return UserStateChangedEvent(old_state=old, new_state=new, created_at=at)


async def _text() -> AsyncIterator[str]:
    yield "hello"


def _utterance(profile: StubProfile):
    return profile.events[1].utterance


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
    agent = _agent(profile)

    message = llm.ChatMessage(
        role="user",
        content=["I see a cat."],
        transcript_confidence=0.93,
    )
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )

    utterance = _utterance(profile)
    assert utterance is not None
    assert utterance.transcript == "I see a cat."
    assert utterance.confidence == 0.93
    assert utterance.start is not None
    assert utterance.end is not None
    assert utterance.end >= utterance.start
    assert [event.name for event in profile.events] == [
        EventName.SESSION_START,
        EventName.UTTERANCE,
        EventName.TURN_END,
    ]
    assert agent.instructions == "FIRST"
    assert agent.current_instruction == profile.instruction


def test_applying_instruction_changes_prompt_and_voice_without_restart() -> None:
    profile = StubProfile(system_prompt="OLD")
    agent = _agent(profile)

    new_instruction = TurnInstruction(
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


def test_tts_node_selects_the_engine_for_the_current_instruction() -> None:
    profile = StubProfile(system_prompt="FIRST")
    cache = RecordingEngineCache()
    agent = _agent(profile, engine_cache=cache)  # type: ignore[arg-type]
    cache.voices.clear()

    agent.tts_node(_text(), ModelSettings())

    assert cache.voices == [profile.instruction.voice]


def test_non_positive_provider_confidence_is_reported_as_not_reported() -> None:
    profile = StubProfile()
    agent = _agent(profile)

    message = llm.ChatMessage(
        role="user",
        content=["hello"],
        transcript_confidence=0.0,
    )
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )

    assert _utterance(profile).confidence is None


def test_absent_provider_confidence_is_reported_as_not_reported() -> None:
    profile = StubProfile()
    agent = _agent(profile)

    message = llm.ChatMessage(role="user", content=["hello"])
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )

    assert _utterance(profile).confidence is None


def test_reported_confidence_is_preserved() -> None:
    profile = StubProfile()
    agent = _agent(profile)

    message = llm.ChatMessage(
        role="user",
        content=["hello"],
        transcript_confidence=0.93,
    )
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )

    assert _utterance(profile).confidence == 0.93


def test_utterance_end_prefers_captured_speech_stop() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: False)
    agent.on_user_state_changed(_state("listening", "speaking", at=100.0))
    agent.on_user_state_changed(_state("speaking", "listening", at=105.0))

    message = llm.ChatMessage(role="user", content=["hi"])
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )

    utterance = _utterance(profile)
    assert utterance.start == 100.0
    assert utterance.end == 105.0


def test_utterance_bounds_fall_back_to_wall_clock_without_speech_events() -> None:
    profile = StubProfile()
    agent = _agent(profile)

    message = llm.ChatMessage(role="user", content=["hi"])
    before = time.time()
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )
    after = time.time()

    utterance = _utterance(profile)
    assert utterance.start == utterance.end
    assert before <= utterance.end <= after


def test_first_speech_onset_does_not_report_silence() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: False)

    agent.on_user_state_changed(_state("listening", "speaking", at=10.0))

    assert [event.name for event in profile.events] == [EventName.SESSION_START]


def test_resumed_speech_reports_the_observed_inter_turn_gap() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: False)

    agent.on_user_state_changed(_state("listening", "speaking", at=10.0))
    agent.on_user_state_changed(_state("speaking", "listening", at=12.0))
    agent.on_user_state_changed(_state("listening", "speaking", at=15.0))

    silences = [
        event.duration
        for event in profile.events
        if event.name is EventName.SILENCE
    ]
    assert silences == [3.0]


def test_away_reports_silence_since_the_last_speech() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: False)

    agent.on_user_state_changed(_state("listening", "speaking", at=10.0))
    agent.on_user_state_changed(_state("speaking", "listening", at=12.0))
    agent.on_user_state_changed(_state("listening", "away", at=40.0))

    silences = [
        event.duration
        for event in profile.events
        if event.name is EventName.SILENCE
    ]
    assert silences == [28.0]


def _commit(agent: GatewayAgent, transcript: str = "hi") -> None:
    message = llm.ChatMessage(role="user", content=[transcript])
    asyncio.run(
        agent.on_user_turn_completed(llm.ChatContext.empty(), message)
    )


def _event_names(profile: StubProfile) -> list[EventName]:
    return [event.name for event in profile.events]


def test_vad_onset_during_speech_does_not_emit_barge_in_yet() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: True)

    agent.on_user_state_changed(_state("listening", "speaking", at=1.0))

    assert EventName.BARGE_IN not in _event_names(profile)


def test_committed_turn_after_onset_emits_one_barge_in_before_the_utterance() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: True)

    agent.on_user_state_changed(_state("listening", "speaking", at=1.0))
    _commit(agent, "cat")

    names = _event_names(profile)
    assert names.count(EventName.BARGE_IN) == 1
    assert names.index(EventName.BARGE_IN) < names.index(EventName.UTTERANCE)


def test_onset_while_the_agent_is_quiet_is_not_a_barge_in() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: False)

    agent.on_user_state_changed(_state("listening", "speaking", at=1.0))
    _commit(agent, "cat")

    assert EventName.BARGE_IN not in _event_names(profile)


def test_noise_that_never_commits_does_not_emit_barge_in() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: True)

    # VAD hears noise while the agent speaks, then the reply resumes.
    agent.on_user_state_changed(_state("listening", "speaking", at=1.0))
    agent.on_agent_false_interruption(AgentFalseInterruptionEvent(resumed=True))

    names = _event_names(profile)
    assert EventName.BARGE_IN not in names

    # A later, ordinary committed turn must not retroactively count as barge-in.
    _commit(agent, "cat")
    assert EventName.BARGE_IN not in _event_names(profile)


def test_unresumed_interruption_stays_pending_until_the_turn_commits() -> None:
    profile = StubProfile()
    agent = _agent(profile, agent_is_speaking=lambda: True)

    agent.on_user_state_changed(_state("listening", "speaking", at=1.0))
    agent.on_agent_false_interruption(AgentFalseInterruptionEvent(resumed=False))
    _commit(agent, "cat")

    assert _event_names(profile).count(EventName.BARGE_IN) == 1


# ---------------------------------------------------------------------------
# Turn handling for low latency (ADR-0010)
# ---------------------------------------------------------------------------


def test_turn_handling_enables_preemptive_generation_with_preemptive_tts() -> None:
    handling = build_turn_handling()

    assert handling["preemptive_generation"] == {
        "enabled": True,
        "preemptive_tts": True,
        "max_retries": 3,
        "max_speech_duration": 10.0,
    }


def test_turn_handling_tightens_vad_endpointing_without_touching_barge_in() -> None:
    handling = build_turn_handling()

    assert handling["endpointing"]["min_delay"] == 0.3
    assert handling["interruption"]["min_words"] == 1
    assert handling["interruption"]["false_interruption_timeout"] == 2.0


def test_stt_options_tighten_asr_sentence_silence() -> None:
    options = build_stt_options()

    assert options["max_sentence_silence"] == 300


def test_vad_options_tighten_the_end_of_speech_silence() -> None:
    options = build_vad_options()

    # Silero's 0.55 s default is the fixed ~577 ms end-of-turn floor; tighten it.
    assert options["min_silence_duration"] == 0.3
