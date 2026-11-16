"""LiveKit Agents worker: Silero VAD -> Paraformer -> Qwen -> CosyVoice.

Dependency inversion is enforced here: this module imports only the
``AgentProfile`` seam and its loader. Which business profile runs is decided by
``$AGENT_PROFILE``, so swapping profiles never edits this file.

Run it with the LiveKit CLI::

    cc-agent dev      # hot reload, for the Playground
    cc-agent start    # production worker
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable

import aiohttp
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    ModelSettings,
    WorkerOptions,
    cli,
    get_job_context,
    llm,
)
from livekit.agents import stt as agents_stt
from livekit.agents import tts as agents_tts
from livekit.agents.voice import ConversationItemAddedEvent
from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    UserStateChangedEvent,
)
from livekit.agents.voice.turn import TurnHandlingOptions
from livekit.plugins import aliyun, silero

from ..config import (
    DASHSCOPE_VARS,
    env_value,
    load_env_file,
    new_http_session,
    require_env,
)
from ..profiles.base import (
    AgentProfile,
    SessionLifecycleConfig,
    TurnInstruction,
    Utterance,
    Voice,
)
from ..profiles.loader import load_profile
from ..report_store import persist_parent_report
from .constraints import (
    ConstraintGuard,
    LLMSentenceRewriter,
    SentenceRewriter,
)
from .metrics import DEFAULT_WINDOW_TURNS, TARGET_TTFT_MS, TurnLatencyCollector

logger = logging.getLogger(__name__)

# --- Conservative barge-in tuning (ticket 03) ------------------------------
# Every tunable knob lives here so field tuning does not have to hunt through
# the session wiring. See README "Barge-in 与 TTFT" for how to read the logs.
BARGE_IN_MIN_DURATION = 0.20
"""Seconds of VAD speech before a barge-in candidate is registered."""
BARGE_IN_MIN_WORDS = 1
"""ASR words required to commit an interruption; one word keeps "cat" working."""
BARGE_IN_FALSE_INTERRUPTION_TIMEOUT = 2.0
"""Silence after a barge-in before the paused reply is declared false and resumes."""
BARGE_IN_RESUME_FALSE_INTERRUPTION = True
"""Resume the paused reply when noise never becomes a committed turn."""
AEC_WARMUP_DURATION = 0.0
"""The framework default (3.0 s) throws away mic audio at every turn start.

The H5 client already runs acoustic echo cancellation, so a gateway-side
warmup would only block the child's first chance to barge in.
"""


def build_turn_handling() -> TurnHandlingOptions:
    """Return the conservative VAD + one-word ASR barge-in configuration.

    A 0.20 s VAD window opens a barge-in candidate, one ASR word confirms it,
    and the framework pauses (never kills) the reply. If no committed turn
    arrives within ``false_interruption_timeout``, the reply resumes. Forcing
    ``mode="vad"`` keeps the decision local and deterministic instead of using
    the cloud adaptive detector.
    """
    return {
        # Avoid the implicit cloud ``TurnDetector`` default; VAD endpointing is
        # deterministic and needs no LiveKit inference credentials.
        "turn_detection": "vad",
        "endpointing": {"mode": "fixed", "min_delay": 0.5, "max_delay": 3.0},
        "interruption": {
            "enabled": True,
            "mode": "vad",
            "min_duration": BARGE_IN_MIN_DURATION,
            "min_words": BARGE_IN_MIN_WORDS,
            "false_interruption_timeout": BARGE_IN_FALSE_INTERRUPTION_TIMEOUT,
            "resume_false_interruption": (
                BARGE_IN_RESUME_FALSE_INTERRUPTION
            ),
            "discard_audio_if_uninterruptible": True,
        },
    }


class SilenceTracker:
    """Derive observed silence durations from user speech-state transitions.

    The tracker only records timestamps and reports elapsed seconds. Silence
    *policy* (how long counts as a prompt, a stuck signal, or session end)
    belongs to the profile tickets, not to the gateway.
    """

    def __init__(self) -> None:
        self._speech_started_at: float | None = None
        self._speech_ended_at: float | None = None

    @property
    def speech_started_at(self) -> float | None:
        return self._speech_started_at

    @property
    def speech_ended_at(self) -> float | None:
        return self._speech_ended_at

    @property
    def is_speaking(self) -> bool:
        """True between a speech onset and the matching speech stop."""
        return self._speech_started_at is not None and self._speech_ended_at is None

    def speech_started(self, at: float) -> float | None:
        """Record a speech onset.

        Returns the gap since the previous speech ended when the child is
        resuming after a turn, and ``None`` for the first turn.
        """
        gap: float | None = None
        if self._speech_started_at is not None and self._speech_ended_at is not None:
            gap = max(0.0, at - self._speech_ended_at)
        self._speech_started_at = at
        self._speech_ended_at = None
        return gap

    def speech_stopped(self, at: float) -> None:
        self._speech_ended_at = at

    def away(self, at: float) -> float:
        """Observed silence when the child goes away, measured from last speech."""
        reference = self._speech_ended_at
        if reference is None:
            reference = self._speech_started_at
        if reference is None:
            reference = at
        return max(0.0, at - reference)


class TtsEngineCache:
    """One Aliyun TTS engine per ``(voice_id, speed, pitch)`` triple.

    The Aliyun plugin freezes voice and rate at construction, so honoring a
    per-turn voice means swapping engines. Engines are reused and only closed
    once, at session shutdown.
    """

    def __init__(self, factory: Callable[[Voice], agents_tts.TTS]) -> None:
        self._factory = factory
        self._engines: dict[Voice, agents_tts.TTS] = {}

    def get(self, voice: Voice) -> agents_tts.TTS:
        engine = self._engines.get(voice)
        if engine is None:
            engine = self._factory(voice)
            self._engines[voice] = engine
        return engine

    async def aclose(self) -> None:
        engines = list(self._engines.values())
        self._engines.clear()
        for engine in engines:
            try:
                await engine.aclose()
            except Exception:  # noqa: BLE001 - one bad engine must not block shutdown
                logger.exception("failed to close TTS engine")


class SessionResources:
    """Owns the session's engines and HTTP session and closes them once.

    Both the shutdown callback and the entrypoint's error path call
    :meth:`close_resources`; the flag makes the second call a no-op.
    """

    def __init__(
        self,
        engine_cache: TtsEngineCache,
        http_session: aiohttp.ClientSession,
    ) -> None:
        self._engine_cache = engine_cache
        self._http_session = http_session
        self._closed = False

    async def close_resources(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._engine_cache.aclose()
        finally:
            await self._http_session.close()


def _reported_confidence(value: float | None) -> float | None:
    """Return provider confidence, or ``None`` when it was not reported.

    Some providers (the Aliyun STT plugin among them) hardcode ``0.0`` instead
    of omitting confidence, so non-positive values mean "not reported".
    """
    if value is None or value <= 0:
        return None
    return value


class GatewayAgent(Agent):
    """Applies ``TurnInstruction`` to the LiveKit agent and feeds the profile.

    The agent is the only bridge between LiveKit events and the profile. It
    never makes business decisions; it forwards events and executes whatever
    instruction comes back.
    """

    def __init__(
        self,
        *,
        profile: AgentProfile,
        instruction: TurnInstruction,
        engine_cache: TtsEngineCache,
        agent_is_speaking: Callable[[], bool] | None = None,
        rewriter: SentenceRewriter | None = None,
        speaker: Callable[[str], Awaitable[None]] | None = None,
        request_session_end: Callable[[], Awaitable[None]] | None = None,
        session_lifecycle: SessionLifecycleConfig | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        latency_collector: TurnLatencyCollector | None = None,
    ) -> None:
        super().__init__(
            instructions=instruction.system_prompt,
            tts=engine_cache.get(instruction.voice),
        )
        self._profile = profile
        self._engine_cache = engine_cache
        self._instruction = instruction
        self._rewriter = rewriter
        self._silence = SilenceTracker()
        self._agent_is_speaking = (
            agent_is_speaking or self._session_agent_is_speaking
        )
        # True when the child started speaking while the agent was speaking.
        # ``on_barge_in`` is only emitted once that turn is committed, so noise
        # that is resumed as a false interruption never reaches the profile.
        self._barge_in_pending = False
        # Proactive speech and session ending are injected so tests can observe
        # them without a LiveKit session. Both default to real session calls.
        self._speaker = speaker or self._session_say
        self._request_session_end = (
            request_session_end or self._end_session_and_job
        )
        self._session_ending = False
        self._profile_ended = False
        # Silence scheduler. The gateway owns turn timing, so it starts the two
        # checkpoints; the profile still decides what (if anything) to say.
        self._lifecycle = session_lifecycle or SessionLifecycleConfig.from_env()
        self._sleep = sleep or asyncio.sleep
        self._scaffold_task: asyncio.Task[None] | None = None
        self._away_task: asyncio.Task[None] | None = None
        self._silence_epoch = 0
        self._turns_completed = 0
        # Conversation items feed two report signals: the assistant reply text
        # and the TTFT sample the latency collector already measures.
        self._latency = latency_collector
        self._report_persisted = False

    def _session_agent_is_speaking(self) -> bool:
        return self.session.agent_state == "speaking"

    @property
    def current_instruction(self) -> TurnInstruction:
        return self._instruction

    async def on_enter(self) -> None:
        """Speak the profile's opening greeting after the session starts."""
        if self._instruction.proactive_text:
            await self._speaker(self._instruction.proactive_text)

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        """Forward the finalized utterance, then apply the next instruction.

        This callback only runs for a committed turn, so it is where a real
        barge-in is confirmed. A VAD onset on its own is never forwarded.
        """
        if self._barge_in_pending:
            self._barge_in_pending = False
            self._profile.on_barge_in()

        transcript = (new_message.text_content or "").strip()
        if transcript:
            ended_at = self._silence.speech_ended_at
            if ended_at is None:
                ended_at = time.time()
            started_at = self._silence.speech_started_at
            if started_at is None:
                started_at = ended_at
            self._profile.on_utterance(
                Utterance(
                    transcript=transcript,
                    confidence=_reported_confidence(
                        new_message.transcript_confidence
                    ),
                    start=started_at,
                    end=ended_at,
                )
            )
        await self.apply_instruction(self._profile.on_turn_end())
        self._turns_completed += 1
        # Measure the child's next silence from the completed turn. This also
        # replaces any window started at VAD speech stop for the same turn.
        self._start_silence_watch()

    def on_user_state_changed(self, event: UserStateChangedEvent) -> None:
        """Translate LiveKit user-state transitions into seam events."""
        if event.new_state == "speaking" and event.old_state != "speaking":
            # Cancel the pending checkpoints before reporting the resumed gap,
            # so a re-engaging child never receives a goodbye from a stale
            # timer. The gap is still reported for signal classification.
            self._cancel_silence_watch()
            gap = self._silence.speech_started(event.created_at)
            if gap is not None:
                # Classification only: the child is already re-engaging, so a
                # proactive/end instruction derived from this gap is never
                # acted on. Ending here would hang up on a child who just spoke.
                self._profile.on_silence(gap)
            if self._agent_is_speaking():
                # Candidate only: the profile hears about it once the turn
                # commits in ``on_user_turn_completed``.
                self._barge_in_pending = True
        elif event.old_state == "speaking" and event.new_state != "speaking":
            self._silence.speech_stopped(event.created_at)
            if self._turns_completed:
                self._start_silence_watch()

        if event.new_state == "away":
            # Classification only: the timer scheduler is authoritative for
            # proactive speech, so a framework away event cannot double-fire.
            # Away-threshold durations are skipped entirely: reporting them
            # here could race the timer and flip the profile's re-prompt state
            # before the timer itself reports the away window.
            duration = self._silence.away(event.created_at)
            if duration < self._lifecycle.away_silence_seconds:
                self._profile.on_silence(duration)

    def on_conversation_item(self, event: ConversationItemAddedEvent) -> None:
        """Feed finalized chat items to the profile's report signals.

        Assistant ``ChatMessage`` text goes to ``on_assistant_utterance``; the
        latency collector's TTFT sample goes to ``record_response_latency``.
        Non-chat items are ignored. The handler stays synchronous, like the
        rest of the event bridge.
        """
        item = event.item
        if isinstance(item, llm.ChatMessage) and item.role == "assistant":
            text = (item.text_content or "").strip()
            if text:
                self._profile.on_assistant_utterance(text)

        if self._latency is not None:
            sample = self._latency.on_conversation_item(event)
            if sample is not None:
                self._profile.record_response_latency(sample.ttft_ms)

    def on_agent_false_interruption(
        self, event: AgentFalseInterruptionEvent
    ) -> None:
        """Drop a pending barge-in when the framework resumes the reply.

        ``resumed=True`` means the onset was noise: the turn never committed,
        so it must not reach the profile. ``resumed=False`` leaves the pending
        flag in place for the upcoming committed turn.
        """
        if event.resumed:
            self._barge_in_pending = False

    def _start_silence_watch(self) -> None:
        """Start the scaffold and away checkpoints for one silence episode.

        A no-op without a running event loop (plain synchronous unit tests);
        in production the checks run as cancellable background tasks.
        """
        if self._session_ending:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._cancel_silence_watch()
        epoch = self._silence_epoch
        self._scaffold_task = loop.create_task(self._scaffold_watch(epoch))
        self._away_task = loop.create_task(self._away_watch(epoch))

    def _cancel_silence_watch(self) -> None:
        """Cancel every pending checkpoint and invalidate in-flight ones."""
        self._silence_epoch += 1
        scaffold, away = self._scaffold_task, self._away_task
        self._scaffold_task = None
        self._away_task = None
        for task in (scaffold, away):
            if task is not None and not task.done():
                task.cancel()

    def _silence_is_current(self, epoch: int) -> bool:
        """True when this episode is still unanswered and no one is speaking."""
        return (
            epoch == self._silence_epoch
            and not self._session_ending
            and not self._silence.is_speaking
        )

    async def _scaffold_watch(self, epoch: int) -> None:
        """At the scaffold threshold, offer a gentle prompt (never an end)."""
        try:
            await self._sleep(self._lifecycle.scaffold_silence_seconds)
            if not self._silence_is_current(epoch) or self._agent_is_speaking():
                return
            await self._speak_silence(self._lifecycle.scaffold_silence_seconds)
        except asyncio.CancelledError:
            return

    async def _away_watch(self, epoch: int) -> None:
        """At the away threshold, re-prompt once, then arm the goodbye window."""
        try:
            await self._sleep(self._lifecycle.away_silence_seconds)
            if not self._silence_is_current(epoch):
                return
            # The scaffold checkpoint is long past; drop a stalled duplicate.
            self._cancel_scaffold_task()
            await self._speak_silence(self._lifecycle.away_silence_seconds)
            if not self._silence_is_current(epoch):
                return
            # Re-prompt spoken. Give the child one more full away window; a
            # speech onset cancels this task before it can say goodbye.
            await self._sleep(self._lifecycle.away_silence_seconds)
            if not self._silence_is_current(epoch):
                return
            await self._speak_silence(self._lifecycle.away_silence_seconds)
        except asyncio.CancelledError:
            return

    def _cancel_scaffold_task(self) -> None:
        task = self._scaffold_task
        self._scaffold_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _speak_silence(self, duration: float) -> None:
        """Ask the profile, then apply and speak any proactive instruction."""
        instruction = self._profile.on_silence(duration)
        if instruction is not None:
            await self._apply_and_react(instruction)

    async def _apply_and_react(self, instruction: TurnInstruction) -> None:
        """Apply an instruction first, then speak and optionally end."""
        if self._session_ending:
            return
        await self.apply_instruction(instruction)
        if instruction.proactive_text:
            await self._speaker(instruction.proactive_text)
        if instruction.end_session:
            self._session_ending = True
            self.end_profile_session()
            await self._request_session_end()

    def end_profile_session(self) -> dict[str, object] | None:
        """Notify the profile exactly once, then build and persist the report.

        The report is an optional profile capability: a profile without
        ``build_parent_report`` (such as the seam stub) still ends normally,
        and no report is invented for it.
        """
        if self._profile_ended:
            return None
        self._profile_ended = True
        self._profile.on_session_end()
        return self.persist_parent_report()

    def persist_parent_report(self) -> dict[str, object] | None:
        """Build and store the parent report once, if the profile supports it.

        Persistence is log-only unless ``$CC_REPORT_PATH`` or
        ``$CC_REPORT_DIR`` is configured; the gateway never writes report files
        into the repo by default.
        """
        if self._report_persisted:
            return None
        builder = getattr(self._profile, "build_parent_report", None)
        if builder is None:
            return None
        self._report_persisted = True
        report: dict[str, object] = builder()
        persist_parent_report(report)
        return report

    async def _session_say(self, text: str) -> None:
        """Default speaker: wait for the fixed text to play out."""
        handle = self.session.say(text, allow_interruptions=True)
        await handle

    async def _end_session_and_job(self) -> None:
        """Default ending: close the session, then end the LiveKit job.

        ``AgentSession.shutdown`` alone leaves the job/room alive, so the job
        context must be shut down too (see ``ARCHITECTURE.md`` and the
        installed LiveKit API notes).
        """
        self.session.shutdown(drain=True)
        ctx = get_job_context(required=False)
        if ctx is not None:
            ctx.shutdown(reason="session_complete")

    async def apply_instruction(self, instruction: TurnInstruction) -> None:
        """Apply prompt and voice for upcoming replies without restarting."""
        self._instruction = instruction
        await self.update_instructions(instruction.system_prompt)
        self._select_engine_for_turn()

    def tts_node(
        self,
        text: AsyncIterable[str],
        model_settings: ModelSettings,
    ) -> AsyncIterable[rtc.AudioFrame]:
        """Guard the LLM reply, then synthesize with the turn's engine.

        Validation is sentence-by-sentence: a compliant sentence is forwarded
        as soon as its boundary arrives. Only a violating sentence waits for
        the single rewrite (or the safe-template fallback), so the TTFT cost is
        localized and visible in the per-turn guard summary.
        """
        self._select_engine_for_turn()
        guard = ConstraintGuard(
            self._profile.get_constraint_card(self._instruction.level),
            self._rewriter,
        )
        return self._synthesize_guarded(text, guard, model_settings)

    async def _synthesize_guarded(
        self,
        text: AsyncIterable[str],
        guard: ConstraintGuard,
        model_settings: ModelSettings,
    ) -> AsyncIterator[rtc.AudioFrame]:
        level = self._instruction.level
        try:
            async for frame in Agent.default.tts_node(
                self, guard.stream(text), model_settings
            ):
                yield frame
        finally:
            guard.log_summary(level)

    def _select_engine_for_turn(self) -> None:
        """Point the agent's TTS at the engine for the current instruction."""
        self._tts = self._engine_cache.get(self._instruction.voice)


def _make_stt(http_session: aiohttp.ClientSession) -> agents_stt.STT:
    return aliyun.STT(
        language=env_value("ASR_LANGUAGE", "en"),
        model=env_value("ASR_MODEL", "paraformer-realtime-v2"),
        http_session=http_session,
    )


def _make_llm() -> llm.LLM:
    return aliyun.LLM(model=env_value("LLM_MODEL", "qwen-plus"))


def _engine_factory(
    http_session: aiohttp.ClientSession,
) -> Callable[[Voice], agents_tts.TTS]:
    model = env_value("TTS_MODEL", "cosyvoice-v3-flash")

    def create(voice: Voice) -> agents_tts.TTS:
        return aliyun.TTS(
            model=model,
            voice=voice.voice_id,
            rate=voice.speed,
            pitch=voice.pitch,
            http_session=http_session,
        )

    return create


async def entrypoint(ctx: JobContext) -> None:
    """Start one voice session and keep it wired until the job shuts down."""
    require_env(*DASHSCOPE_VARS)
    profile = load_profile()
    instruction = profile.on_session_start()

    http_session = new_http_session()
    engine_cache = TtsEngineCache(_engine_factory(http_session))
    resources = SessionResources(engine_cache, http_session)
    try:
        llm_model = _make_llm()
        session: AgentSession[None] = AgentSession(
            stt=_make_stt(http_session),
            llm=llm_model,
            tts=engine_cache.get(instruction.voice),
            vad=silero.VAD.load(),
            aec_warmup_duration=AEC_WARMUP_DURATION,
            turn_handling=build_turn_handling(),
        )
        latency = TurnLatencyCollector(
            window=DEFAULT_WINDOW_TURNS,
            target_ms=TARGET_TTFT_MS,
            logger=logger,
        )
        agent = GatewayAgent(
            profile=profile,
            instruction=instruction,
            engine_cache=engine_cache,
            rewriter=LLMSentenceRewriter(llm_model),
            latency_collector=latency,
        )
        session.on("user_state_changed", agent.on_user_state_changed)
        session.on(
            "agent_false_interruption", agent.on_agent_false_interruption
        )
        session.on("conversation_item_added", agent.on_conversation_item)

        async def on_shutdown() -> None:
            try:
                # The agent may already have ended the profile after a goodbye;
                # this guarded call keeps the two shutdown paths from firing it
                # twice.
                agent.end_profile_session()
            finally:
                await resources.close_resources()

        ctx.add_shutdown_callback(on_shutdown)
        await ctx.connect()
        await session.start(room=ctx.room, agent=agent)
        logger.info(
            "gateway session started: profile=%s level=%s voice=%s",
            type(profile).__name__,
            instruction.level,
            instruction.voice.voice_id,
        )
    except Exception:
        await resources.close_resources()
        raise


def main() -> None:
    """Console entry point for ``cc-agent dev`` / ``cc-agent start``."""
    load_env_file()
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))


if __name__ == "__main__":
    main()
