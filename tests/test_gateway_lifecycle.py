"""Gateway lifecycle integration: proactive speech and exactly-once ending.

The gateway is exercised through its synchronous event handlers with injected
async speaker/end callbacks, so no session, audio or network is involved.
"""

from __future__ import annotations

import asyncio

from livekit.agents import llm
from livekit.agents.voice.events import UserStateChangedEvent

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.profiles.base import (
    ConstraintCard,
    TurnInstruction,
    Utterance,
    Voice,
)
from tests.support.fakes import FakeEngine


def _instruction(
    *, proactive_text: str = "", end_session: bool = False
) -> TurnInstruction:
    return TurnInstruction(
        system_prompt="PROMPT",
        voice=Voice("voice", 0.8, 1.0),
        level=2,
        mode="immersion",
        proactive_text=proactive_text,
        end_session=end_session,
    )


class ScriptedProfile:
    """A seam-shaped profile whose silence response is scripted by the test."""

    def __init__(
        self,
        *,
        start_instruction: TurnInstruction | None = None,
        silence_instruction: TurnInstruction | None = None,
    ) -> None:
        self._start = start_instruction or _instruction()
        self.silence_instruction = silence_instruction
        self.silence_durations: list[float] = []
        self.utterances: list[Utterance] = []
        self.end_count = 0
        self.barge_in_count = 0

    def on_session_start(self) -> TurnInstruction:
        return self._start

    def on_utterance(self, utterance: Utterance) -> None:
        self.utterances.append(utterance)

    def on_silence(self, duration: float) -> TurnInstruction | None:
        self.silence_durations.append(duration)
        return self.silence_instruction

    def on_barge_in(self) -> None:
        self.barge_in_count += 1

    def on_turn_end(self) -> TurnInstruction:
        return self._start

    def on_session_end(self) -> None:
        self.end_count += 1

    def get_constraint_card(self, level: int) -> ConstraintCard:
        return ConstraintCard(("I see a [n].",), ("cat",), 6, 0.8)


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
    profile: ScriptedProfile,
    *,
    speaker: Speaker | None = None,
    end_requester: EndRequester | None = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=speaker,
        request_session_end=end_requester,
    )


def _state(old: str, new: str, *, at: float) -> UserStateChangedEvent:
    return UserStateChangedEvent(old_state=old, new_state=new, created_at=at)


def _drive_to_away(agent: GatewayAgent, *, at: float = 42.0) -> None:
    """Speak once, stop at t=12, then let the child go away at ``at``."""
    agent.on_user_state_changed(_state("listening", "speaking", at=10.0))
    agent.on_user_state_changed(_state("speaking", "listening", at=12.0))
    agent.on_user_state_changed(_state("listening", "away", at=at))


def test_greeting_is_spoken_when_the_agent_enters() -> None:
    profile = ScriptedProfile(
        start_instruction=_instruction(proactive_text="Hi! Let's play.")
    )
    speaker = Speaker()
    agent = _agent(profile, speaker=speaker)

    asyncio.run(agent.on_enter())

    assert speaker.spoken == ["Hi! Let's play."]


def test_proactive_silence_instruction_is_spoken_without_ending() -> None:
    profile = ScriptedProfile(
        silence_instruction=_instruction(proactive_text="Take your time. Try again.")
    )
    speaker = Speaker()
    end_requester = EndRequester()
    agent = _agent(profile, speaker=speaker, end_requester=end_requester)

    _drive_to_away(agent)

    assert speaker.spoken == ["Take your time. Try again."]
    assert end_requester.calls == 0
    assert profile.end_count == 0


def test_end_session_speaks_goodbye_calls_end_once_and_requests_shutdown() -> None:
    profile = ScriptedProfile(
        silence_instruction=_instruction(
            proactive_text="Bye bye! Good job!", end_session=True
        )
    )
    speaker = Speaker()
    end_requester = EndRequester()
    agent = _agent(profile, speaker=speaker, end_requester=end_requester)

    _drive_to_away(agent)

    assert speaker.spoken == ["Bye bye! Good job!"]
    assert profile.end_count == 1
    assert end_requester.calls == 1

    # Repeated shutdown callbacks or a late away event must not fire twice.
    agent.end_profile_session()
    agent.on_user_state_changed(_state("listening", "away", at=60.0))

    assert profile.end_count == 1
    assert end_requester.calls == 1


def test_normal_turns_and_silences_neither_speak_proactively_nor_end() -> None:
    profile = ScriptedProfile()
    speaker = Speaker()
    end_requester = EndRequester()
    agent = _agent(profile, speaker=speaker, end_requester=end_requester)

    _drive_to_away(agent)
    message = llm.ChatMessage(role="user", content=["I see a cat."])
    asyncio.run(agent.on_user_turn_completed(llm.ChatContext.empty(), message))

    assert speaker.spoken == []
    assert end_requester.calls == 0
    assert profile.end_count == 0
    assert len(profile.utterances) == 1


def test_speech_onset_after_a_long_gap_never_ends_the_reengaged_child() -> None:
    profile = ScriptedProfile(
        silence_instruction=_instruction(
            proactive_text="Bye bye!", end_session=True
        )
    )
    speaker = Speaker()
    end_requester = EndRequester()
    agent = _agent(profile, speaker=speaker, end_requester=end_requester)

    agent.on_user_state_changed(_state("listening", "speaking", at=10.0))
    agent.on_user_state_changed(_state("speaking", "listening", at=12.0))
    # The child speaks again after a 38s gap: this is re-engagement, not away.
    agent.on_user_state_changed(_state("listening", "speaking", at=50.0))

    assert profile.silence_durations == [38.0]
    assert speaker.spoken == []
    assert end_requester.calls == 0
    assert profile.end_count == 0
