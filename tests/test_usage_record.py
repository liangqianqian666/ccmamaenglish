"""Usage Record: real LLM tokens plus estimated ASR/TTS cost per session.

Everything is exercised through the gateway event seam: fake session events,
fake speaker/end callbacks, an injectable sleep and an injectable clock.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from livekit.agents import llm
from livekit.agents.metrics.usage import AgentSessionUsage, LLMModelUsage
from livekit.agents.voice.events import (
    SessionUsageUpdatedEvent,
    UserStateChangedEvent,
)
from livekit.agents.voice import ConversationItemAddedEvent

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.gateway.session_context import SessionContext
from ccmamaenglish.gateway.usage import PriceTable
from ccmamaenglish.profiles.base import (
    ConstraintCard,
    SessionLifecycleConfig,
    TurnInstruction,
    Voice,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from tests.support.fakes import FakeEngine


class FakeClock:
    def __init__(self, *times: float) -> None:
        self._times = list(times)

    def __call__(self) -> float:
        return self._times.pop(0)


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
    def __init__(self) -> None:
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []

    async def __call__(self, delay: float) -> None:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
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
        raise AssertionError(f"no pending sleep for {delay!r}")


class ScriptedProfile:
    """A seam-shaped profile whose silence response is scripted by the test."""

    def __init__(
        self,
        *,
        silence_instruction: TurnInstruction | None = None,
    ) -> None:
        self._instruction = TurnInstruction(
            system_prompt="PROMPT",
            voice=Voice("voice", 0.8, 1.0),
            level=2,
            mode="immersion",
        )
        self.silence_instruction = silence_instruction
        self.session_id = "scripted-session"
        self.end_count = 0
        self.assistant_texts: list[str] = []

    def on_session_start(self) -> TurnInstruction:
        return self._instruction

    def on_utterance(self, utterance) -> None:
        pass

    def observe_silence(self, duration: float) -> None:
        pass

    def on_silence(self, duration: float) -> TurnInstruction | None:
        return self.silence_instruction

    def on_barge_in(self) -> None:
        pass

    def on_turn_end(self) -> TurnInstruction:
        return self._instruction

    def on_session_end(self) -> None:
        self.end_count += 1

    def on_assistant_utterance(self, text: str) -> None:
        self.assistant_texts.append(text)

    def record_response_latency(self, latency_ms: float) -> None:
        pass

    def get_constraint_card(self, level: int) -> ConstraintCard:
        return ConstraintCard(("I see a [n].",), ("cat",), 6, 0.8)


def _metadata() -> str:
    return json.dumps(
        {
            "session_id": "sess-1",
            "account_id": "acct-1",
            "child": {"profile_id": "child-1", "name": "Mia", "age": 5},
            "limits": {
                "session_cap_seconds": 1800,
                "daily_remaining_seconds": 7200,
            },
        }
    )


def _state(old: str, new: str, *, at: float) -> UserStateChangedEvent:
    return UserStateChangedEvent(old_state=old, new_state=new, created_at=at)


def _usage_event(
    prompt_tokens: int = 0, completion_tokens: int = 0
) -> SessionUsageUpdatedEvent:
    return SessionUsageUpdatedEvent(
        usage=AgentSessionUsage(
            model_usage=[
                LLMModelUsage(
                    provider="unknown",
                    model="unknown",
                    input_tokens=prompt_tokens,
                    output_tokens=completion_tokens,
                )
            ]
        )
    )


def _assistant_item(text: str) -> ConversationItemAddedEvent:
    return ConversationItemAddedEvent(
        item=llm.ChatMessage(role="assistant", content=[text])
    )


def _agent(
    profile,
    *,
    speaker: Speaker | None = None,
    end_requester: EndRequester | None = None,
    sleep: ManualSleep | None = None,
    lifecycle: SessionLifecycleConfig | None = None,
    context: SessionContext | None = None,
    price_table: PriceTable | None = None,
    clock=None,
    session_cap_seconds: float | None = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=speaker or Speaker(),
        request_session_end=end_requester or EndRequester(),
        session_lifecycle=lifecycle,
        sleep=sleep,
        session_context=context,
        price_table=price_table,
        clock=clock,
        session_cap_seconds=session_cap_seconds,
    )


def _simple_prices() -> PriceTable:
    return PriceTable(
        llm_input_per_1k_tokens_cny=1.0,
        llm_output_per_1k_tokens_cny=2.0,
        asr_per_second_cny=1.0,
        tts_per_character_cny=1.0,
    )


def test_usage_record_aggregates_tokens_estimates_and_cost() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        lifecycle = SessionLifecycleConfig()
        context = SessionContext.from_metadata(_metadata())
        profile = ChildEnglishProfile(
            child_profile=context.child,
            lifecycle_config=lifecycle,
            clock=lambda: 50.0,
        )
        clock = FakeClock(1000.0, 1100.0)
        agent = _agent(
            profile,
            sleep=sleep,
            lifecycle=lifecycle,
            context=context,
            price_table=_simple_prices(),
            clock=clock,
        )

        await agent.on_enter()
        greeting_chars = len(profile.on_session_start().proactive_text)

        # Two seconds of child speech.
        agent.on_user_state_changed(_state("listening", "speaking", at=1005.0))
        agent.on_user_state_changed(_state("speaking", "listening", at=1007.0))
        message = llm.ChatMessage(role="user", content=["I see a cat."])
        await agent.on_user_turn_completed(llm.ChatContext.empty(), message)

        # Assistant reply text and the cumulative LLM usage snapshot.
        agent.on_conversation_item(_assistant_item("Hello there."))
        agent.on_session_usage(_usage_event(prompt_tokens=120, completion_tokens=45))

        agent.end_profile_session()
        record = agent.build_usage_record()

        assert record["session_id"] == "sess-1"
        assert record["account_id"] == "acct-1"
        assert record["child_profile_id"] == "child-1"
        assert record["started_at"] == datetime.fromtimestamp(
            1000.0, tz=timezone.utc
        ).isoformat()
        assert record["ended_at"] == datetime.fromtimestamp(
            1100.0, tz=timezone.utc
        ).isoformat()
        assert record["duration_seconds"] == 100.0
        assert record["conversation_seconds"] == 100.0
        assert record["end_reason"] == "completed"
        assert record["llm"] == {"prompt_tokens": 120, "completion_tokens": 45}
        assert record["asr_estimated_seconds"] == 2.0
        # Greeting (20 chars) + assistant reply (12 chars) at 1.0 CNY/char.
        assert record["tts_estimated_characters"] == greeting_chars + len(
            "Hello there."
        )
        assert greeting_chars == 20
        # 120/1000*1.0 + 45/1000*2.0 + 2.0*1.0 + 32*1.0
        assert record["estimated_cost_cny"] == 34.21

    asyncio.run(run())


def test_usage_record_end_reason_for_away_goodbye() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        goodbye = TurnInstruction(
            system_prompt="PROMPT",
            voice=Voice("voice", 0.8, 1.0),
            level=2,
            mode="immersion",
            proactive_text="Bye bye!",
            end_session=True,
        )
        profile = ScriptedProfile(silence_instruction=goodbye)
        agent = _agent(profile, sleep=sleep)

        await agent.on_enter()
        # Completed turn primes the silence timers.
        message = llm.ChatMessage(role="user", content=["hi"])
        await agent.on_user_turn_completed(llm.ChatContext.empty(), message)
        await asyncio.sleep(0)
        sleep.fire(90.0)
        await asyncio.sleep(0)

        record = agent.build_usage_record()
        assert record["end_reason"] == "away_goodbye"
        assert record["session_id"] == "scripted-session"

    asyncio.run(run())


def test_usage_record_end_reason_for_session_cap() -> None:
    async def run() -> None:
        sleep = ManualSleep()
        lifecycle = SessionLifecycleConfig()
        profile = ChildEnglishProfile(
            initial_level_override=2,
            lifecycle_config=lifecycle,
            clock=lambda: 50.0,
        )
        agent = _agent(
            profile,
            sleep=sleep,
            lifecycle=lifecycle,
            session_cap_seconds=1800.0,
        )

        await agent.on_enter()
        await asyncio.sleep(0)
        sleep.fire(1800.0)
        await asyncio.sleep(0)

        record = agent.build_usage_record()
        assert record["end_reason"] == "session_cap"

    asyncio.run(run())


def test_usage_record_end_reason_for_error_shutdown() -> None:
    profile = ScriptedProfile()
    agent = _agent(profile)

    agent.end_profile_session(end_reason="error")

    record = agent.build_usage_record()
    assert record["end_reason"] == "error"


def test_usage_record_is_built_once_and_has_zero_defaults() -> None:
    profile = ScriptedProfile()
    agent = _agent(profile)

    agent.end_profile_session()
    first = agent.build_usage_record()
    agent.end_profile_session()

    assert agent.build_usage_record() == first
    assert first["llm"] == {"prompt_tokens": 0, "completion_tokens": 0}
    assert first["asr_estimated_seconds"] == 0.0
    assert first["tts_estimated_characters"] == 0
    assert first["estimated_cost_cny"] == 0.0


def test_local_mode_usage_record_has_empty_account_ids() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2,
        session_id="local-session",
        clock=lambda: 50.0,
    )
    agent = _agent(profile)

    agent.end_profile_session()
    record = agent.build_usage_record()

    assert record["session_id"] == "local-session"
    assert record["account_id"] == ""
    assert record["child_profile_id"] == ""


def test_prompt_tokens_are_replaced_by_the_cumulative_snapshot() -> None:
    profile = ScriptedProfile()
    agent = _agent(profile)

    agent.on_session_usage(_usage_event(prompt_tokens=10, completion_tokens=5))
    agent.on_session_usage(_usage_event(prompt_tokens=120, completion_tokens=45))
    agent.end_profile_session()

    record = agent.build_usage_record()
    assert record["llm"] == {"prompt_tokens": 120, "completion_tokens": 45}


def test_end_reason_constants_are_the_five_values_the_cloud_accepts() -> None:
    from ccmamaenglish.gateway.usage import END_REASONS

    assert END_REASONS == (
        "completed",
        "away_goodbye",
        "session_cap",
        "parent_exit",
        "error",
    )


def test_usage_record_reports_wasted_preemptive_generations() -> None:
    from livekit.agents.voice.events import SpeechCreatedEvent
    from livekit.agents.voice.speech_handle import SpeechHandle

    async def run() -> tuple[object, object]:
        profile = ScriptedProfile()
        agent = _agent(profile)

        def speech(source: str) -> SpeechCreatedEvent:
            return SpeechCreatedEvent(
                speech_handle=SpeechHandle.create(allow_interruptions=True),
                user_initiated=True,
                source=source,  # type: ignore[arg-type]
            )

        # Two reply generations for one landed reply: the first was discarded.
        agent.on_speech_created(speech("generate_reply"))
        agent.on_speech_created(speech("generate_reply"))
        # Proactive speech is not a reply generation and must not count.
        agent.on_speech_created(speech("say"))
        agent.on_conversation_item(_assistant_item("Hello there."))
        # Billed completion tokens minus the finalized reply (~3 tokens).
        agent.on_session_usage(
            _usage_event(prompt_tokens=50, completion_tokens=45)
        )
        agent.end_profile_session()

        record = agent.build_usage_record()
        return (
            record["wasted_generation_count"],
            record["wasted_generation_tokens_estimated"],
        )

    assert asyncio.run(run()) == (1, 42)


def test_usage_record_defaults_waste_fields_to_zero() -> None:
    profile = ScriptedProfile()
    agent = _agent(profile)

    agent.end_profile_session()
    record = agent.build_usage_record()

    assert record["wasted_generation_count"] == 0
    assert record["wasted_generation_tokens_estimated"] == 0
