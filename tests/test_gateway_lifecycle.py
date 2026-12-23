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
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import (
    EndRequester,
    FakeEngine,
    ManualSleep,
    Speaker,
)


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
        self.observed_silences: list[float] = []
        self.utterances: list[Utterance] = []
        self.end_count = 0
        self.barge_in_count = 0
        self.assistant_texts: list[str] = []
        self.response_latencies: list[float] = []

    def on_session_start(self) -> TurnInstruction:
        return self._start

    def on_utterance(self, utterance: Utterance) -> None:
        self.utterances.append(utterance)

    def observe_silence(self, duration: float) -> None:
        self.observed_silences.append(duration)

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


def _agent(
    profile: ScriptedProfile | ChildEnglishProfile,
    *,
    speaker: Speaker | None = None,
    end_requester: EndRequester | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    lifecycle: SessionLifecycleConfig | None = None,
    session_cap_seconds: float | None = None,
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
        session_cap_seconds=session_cap_seconds,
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

        assert sorted(sleep.pending()) == [2.5, 90.0]
        sleep.fire(2.5)
        await _settle()

        assert speaker.spoken == ["Take your time. Try again."]
        assert profile.silence_durations == [2.5]
        assert end_requester.calls == 0
        assert profile.end_count == 0
        # The scaffold checkpoint never repeats inside one silence episode.
        assert sleep.pending() == [90.0]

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
        assert sorted(sleep.pending()) == [2.5, 90.0]

        sleep.fire(2.5)
        await _settle()
        assert len(speaker.spoken) == 1
        assert profile.session_ended is False

        # 90s: one re-prompt, then a 30s grace window is armed.
        sleep.fire(90.0)
        await _settle()
        assert len(speaker.spoken) == 2
        assert profile.session_ended is False
        assert end_requester.calls == 0
        assert sleep.pending() == [30.0]

        # No answer within the grace window: gentle goodbye and exactly-once end.
        sleep.fire(30.0)
        await _settle()
        assert profile.session_ended is True
        assert "bye" in speaker.spoken[-1].casefold()
        assert end_requester.calls == 1
        assert sleep.pending() == []

    asyncio.run(run())


def test_away_grace_window_is_configurable() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        lifecycle = SessionLifecycleConfig(
            scaffold_silence_seconds=2.5,
            away_silence_seconds=90.0,
            away_grace_seconds=10.0,
        )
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
        assert sorted(sleep.pending()) == [2.5, 90.0]

        sleep.fire(90.0)
        await _settle()
        assert sleep.pending() == [10.0]
        assert profile.session_ended is False
        assert end_requester.calls == 0

        sleep.fire(10.0)
        await _settle()
        assert profile.session_ended is True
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
        assert sorted(sleep.pending()) == [2.5, 90.0]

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

        assert sorted(sleep.pending()) == [2.5, 90.0]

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

    # Speech onset is classification only: it must never call the proactive
    # ``on_silence`` path or act on its instruction.
    assert profile.observed_silences == [38.0]
    assert profile.silence_durations == []
    assert speaker.spoken == []
    assert end_requester.calls == 0
    assert profile.end_count == 0


def test_framework_away_event_reports_an_observed_gap_without_speaking() -> None:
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
    # A >=30s framework away transition is still only an observation.
    agent.on_user_state_changed(_state("listening", "away", at=60.0))

    assert profile.observed_silences == [48.0]
    assert profile.silence_durations == []
    assert speaker.spoken == []
    assert end_requester.calls == 0
    assert profile.end_count == 0

    # The speech onset that ends the same absence reports only the delta, so
    # the gateway never counts the same interval twice.
    agent.on_user_state_changed(_state("away", "speaking", at=70.0))
    assert profile.observed_silences == [48.0, 10.0]


def test_a_sixty_second_absence_reports_sixty_seconds_not_timer_checkpoints() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        lifecycle = SessionLifecycleConfig()
        profile = ChildEnglishProfile(
            initial_level_override=2,
            lifecycle_config=lifecycle,
            clock=lambda: 100.0,
        )
        agent = _agent(
            profile,
            speaker=Speaker(),
            sleep=sleep,
            lifecycle=lifecycle,
        )

        agent.on_user_state_changed(_state("listening", "speaking", at=0.0))
        agent.on_user_state_changed(_state("speaking", "listening", at=1.0))
        await _complete_turn(agent)
        await _settle()

        # The 2.5s/30s checkpoints are proactive-only.
        sleep.fire(2.5)
        await _settle()
        sleep.fire(90.0)
        await _settle()

        # The child re-engages after a real 60s gap: that is the only observed
        # silence, so the report must not add the timer checkpoints.
        agent.on_user_state_changed(_state("listening", "speaking", at=61.0))

        metrics = profile.build_parent_report()["metrics"]
        assert metrics["silence_total_ms"] == 60000

    asyncio.run(run())


def test_a_long_framework_gap_does_not_rotate_the_topic_or_arm_a_goodbye() -> None:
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

        start = profile.on_session_start()
        await _complete_turn(agent, "这是苹果。")
        await _settle()
        topic_after_turn = profile.on_turn_end().topic_hint

        # Speech stops, then the child returns after a 45s gap. The gap is
        # classified but must not trigger the away re-prompt/goodbye path.
        agent.on_user_state_changed(_state("speaking", "listening", at=10.0))
        agent.on_user_state_changed(_state("listening", "speaking", at=55.0))
        await _settle()

        assert profile.session_ended is False
        assert profile.on_turn_end().topic_hint == topic_after_turn
        # The topic is still the original cold-start activity, not rotated.
        assert topic_after_turn == start.topic_hint
        # A later away silence starts with a re-prompt, never a goodbye.
        reprompt = profile.on_silence(90.0)
        assert reprompt is not None and reprompt.end_session is False
        assert speaker.spoken == []

    asyncio.run(run())


def test_session_cap_says_goodbye_and_ends_once() -> None:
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
            session_cap_seconds=1800.0,
        )

        await agent.on_enter()
        await _settle()
        assert sleep.pending() == [1770.0]

        # 30 s before the Cap: a spoken wrap-up heads-up, no ending yet.
        sleep.fire(1770.0)
        await _settle()
        assert profile.session_ended is False
        assert end_requester.calls == 0
        assert "time" in speaker.spoken[-1].casefold()
        assert "bye" not in speaker.spoken[-1].casefold()
        assert sleep.pending() == [30.0]

        sleep.fire(30.0)
        await _settle()

        assert profile.session_ended is True
        assert end_requester.calls == 1
        assert "bye" in speaker.spoken[-1].casefold()
        assert sleep.pending() == []

    asyncio.run(run())


def test_short_session_cap_skips_the_warning() -> None:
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
            session_cap_seconds=20.0,
        )

        await agent.on_enter()
        await _settle()
        # The day's remaining time leaves no room for a warning window.
        assert sleep.pending() == [20.0]

        sleep.fire(20.0)
        await _settle()

        assert profile.session_ended is True
        assert end_requester.calls == 1
        assert "bye" in speaker.spoken[-1].casefold()
        assert "time" not in speaker.spoken[-1].casefold()

    asyncio.run(run())


def test_no_session_cap_timer_in_local_mode() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        profile = ChildEnglishProfile(
            initial_level_override=2, clock=lambda: 100.0
        )
        agent = _agent(profile, speaker=Speaker(), sleep=sleep)

        await agent.on_enter()
        await _settle()

        assert sleep.pending() == []

    asyncio.run(run())


def test_another_end_cancels_the_pending_session_cap_timer() -> None:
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
            session_cap_seconds=1800.0,
        )

        await agent.on_enter()
        await _complete_turn(agent)
        await _settle()
        sleep.fire(2.5)
        await _settle()
        sleep.fire(90.0)
        await _settle()
        sleep.fire(30.0)
        await _settle()
        assert profile.session_ended is True
        assert end_requester.calls == 1

        assert 1770.0 not in sleep.pending()

    asyncio.run(run())


def test_session_cap_ends_gracefully_for_a_profile_without_the_hook() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        profile = StubProfile()
        speaker = Speaker()
        end_requester = EndRequester()
        agent = _agent(
            profile,
            speaker=speaker,
            end_requester=end_requester,
            sleep=sleep,
            session_cap_seconds=1800.0,
        )

        await agent.on_enter()
        await _settle()
        assert sleep.pending() == [1800.0]

        sleep.fire(1800.0)
        await _settle()

        assert end_requester.calls == 1
        assert speaker.spoken == []
        assert agent.build_usage_record()["end_reason"] == "session_cap"

    asyncio.run(run())
