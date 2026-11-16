"""Gateway lifecycle integration: proactive speech and exactly-once ending.

The gateway is exercised through its synchronous event handlers with injected
async speaker/end callbacks and an injectable sleep. No session, audio, network
or real waiting is involved.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from livekit.agents import llm
from livekit.agents.voice.events import UserStateChangedEvent

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.profiles.base import (
    ConstraintCard,
    SessionLifecycleConfig,
    TurnInstruction,
    Utterance,
    Voice,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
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
        self.assistant_texts: list[str] = []
        self.response_latencies: list[float] = []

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

    def on_assistant_utterance(self, text: str) -> None:
        self.assistant_texts.append(text)

    def record_response_latency(self, latency_ms: float) -> None:
        self.response_latencies.append(latency_ms)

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


class ManualSleep:
    """An injectable sleep that only resolves when the test fires it."""

    def __init__(self) -> None:
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        self.delays.append(delay)
        self._waiters.append((delay, future))
        try:
            await future
        finally:
            self._waiters = [
                (value, waiter)
                for value, waiter in self._waiters
                if waiter is not future
            ]

    def pending(self) -> list[float]:
        return [delay for delay, waiter in self._waiters if not waiter.done()]

    def fire(self, delay: float) -> None:
        for value, waiter in self._waiters:
            if value == delay and not waiter.done():
                waiter.set_result(None)
                return
        raise AssertionError(
            f"no pending sleep for {delay!r}; pending={self.pending()!r}"
        )


def _agent(
    profile: ScriptedProfile | ChildEnglishProfile,
    *,
    speaker: Speaker | None = None,
    end_requester: EndRequester | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    lifecycle: SessionLifecycleConfig | None = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=speaker,
        request_session_end=end_requester,
        session_lifecycle=lifecycle,
        sleep=sleep,
    )


def _state(old: str, new: str, *, at: float) -> UserStateChangedEvent:
    return UserStateChangedEvent(old_state=old, new_state=new, created_at=at)


async def _complete_turn(
    agent: GatewayAgent, transcript: str = "I see a cat."
) -> None:
    message = llm.ChatMessage(role="user", content=[transcript])
    await agent.on_user_turn_completed(llm.ChatContext.empty(), message)


async def _settle(rounds: int = 6) -> None:
    """Let scheduled tasks start, act, and re-arm their sleeps."""
    for _ in range(rounds):
        await asyncio.sleep(0)


def test_greeting_is_spoken_when_the_agent_enters() -> None:
    profile = ScriptedProfile(
        start_instruction=_instruction(proactive_text="Hi! Let's play.")
    )
    speaker = Speaker()
    agent = _agent(profile, speaker=speaker)

    asyncio.run(agent.on_enter())

    assert speaker.spoken == ["Hi! Let's play."]


def test_scaffold_timer_fires_once_and_speaks_without_ending() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        profile = ScriptedProfile(
            silence_instruction=_instruction(
                proactive_text="Take your time. Try again."
            )
        )
        speaker = Speaker()
        end_requester = EndRequester()
        agent = _agent(
            profile,
            speaker=speaker,
            end_requester=end_requester,
            sleep=sleep,
        )

        await _complete_turn(agent)
        await _settle()

        assert sorted(sleep.pending()) == [2.5, 30.0]
        sleep.fire(2.5)
        await _settle()

        assert speaker.spoken == ["Take your time. Try again."]
        assert profile.silence_durations == [2.5]
        assert end_requester.calls == 0
        assert profile.end_count == 0
        # The scaffold checkpoint never repeats inside one silence episode.
        assert sleep.pending() == [30.0]

    asyncio.run(run())


def test_away_timer_re_prompts_then_the_next_window_says_goodbye() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        lifecycle = SessionLifecycleConfig()
        profile = ChildEnglishProfile(
            initial_level_override=2,
            lifecycle_config=lifecycle,
            clock=lambda: 100.0,
        )
        speaker = Speaker()
        end_requester = EndRequester()
        agent = _agent(
            profile,
            speaker=speaker,
            end_requester=end_requester,
            sleep=sleep,
            lifecycle=lifecycle,
        )

        await _complete_turn(agent)
        await _settle()
        assert sorted(sleep.pending()) == [2.5, 30.0]

        sleep.fire(2.5)
        await _settle()
        assert len(speaker.spoken) == 1
        assert profile.session_ended is False

        # 30s: one re-prompt, then a fresh away window is armed.
        sleep.fire(30.0)
        await _settle()
        assert len(speaker.spoken) == 2
        assert profile.session_ended is False
        assert end_requester.calls == 0
        assert sleep.pending() == [30.0]

        # Second unanswered away window: gentle goodbye and exactly-once end.
        sleep.fire(30.0)
        await _settle()
        assert profile.session_ended is True
        assert "bye" in speaker.spoken[-1].casefold()
        assert end_requester.calls == 1
        assert sleep.pending() == []

    asyncio.run(run())


def test_speech_onset_cancels_pending_timers() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        profile = ScriptedProfile(
            silence_instruction=_instruction(
                proactive_text="Bye bye!", end_session=True
            )
        )
        speaker = Speaker()
        end_requester = EndRequester()
        agent = _agent(
            profile,
            speaker=speaker,
            end_requester=end_requester,
            sleep=sleep,
        )

        await _complete_turn(agent)
        await _settle()
        assert sorted(sleep.pending()) == [2.5, 30.0]

        agent.on_user_state_changed(_state("listening", "speaking", at=10.0))
        await _settle()

        assert sleep.pending() == []
        assert speaker.spoken == []
        assert end_requester.calls == 0
        assert profile.end_count == 0

    asyncio.run(run())


def test_restarting_the_silence_window_does_not_duplicate_timers() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        profile = ScriptedProfile()
        agent = _agent(profile, speaker=Speaker(), sleep=sleep)

        await _complete_turn(agent)
        await _settle()
        # Another turn end restarts the same two checkpoints, not four.
        await _complete_turn(agent)
        await _settle()

        assert sorted(sleep.pending()) == [2.5, 30.0]

    asyncio.run(run())


def test_normal_turns_and_silences_neither_speak_proactively_nor_end() -> None:
    profile = ScriptedProfile()
    speaker = Speaker()
    end_requester = EndRequester()
    agent = _agent(profile, speaker=speaker, end_requester=end_requester)

    # No running loop: timer scheduling is a no-op and the handlers stay sync.
    agent.on_user_state_changed(_state("listening", "speaking", at=10.0))
    agent.on_user_state_changed(_state("speaking", "listening", at=12.0))
    agent.on_user_state_changed(_state("listening", "away", at=42.0))
    asyncio.run(_complete_turn(agent))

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
