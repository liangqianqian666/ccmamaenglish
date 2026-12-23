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
from collections.abc import (
    AsyncIterable,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
)
from dataclasses import replace
from typing import Any, TypedDict

import aiohttp
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    ModelSettings,
    RecordingOptions,
    WorkerOptions,
    cli,
    get_job_context,
    llm,
)
from livekit.agents import stt as agents_stt
from livekit.agents import tts as agents_tts
from livekit.agents import vad as agents_vad
from livekit.agents.metrics.usage import AgentSessionUsage
from livekit.agents.voice import ConversationItemAddedEvent
from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    AgentStateChangedEvent,
    CloseEvent,
    SessionUsageUpdatedEvent,
    SpeechCreatedEvent,
    UserInputTranscribedEvent,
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
    InteractionQualityAware,
    ParentCommandAware,
    ParentReportAware,
    SessionCapAware,
    SessionCapWarningAware,
    SessionIdentity,
    SessionLifecycleConfig,
    SessionMemoAware,
    TurnInstruction,
    Utterance,
    Voice,
)
from ..profiles.loader import load_profile
from ..report_store import persist_parent_report
from .aliyun_tts_compat import patch_aliyun_tts
from .constraints import (
    ConstraintGuard,
    LLMSentenceRewriter,
    SentenceRewriter,
)
from .metrics import DEFAULT_WINDOW_TURNS, TARGET_TTFT_MS, TurnLatencyCollector
from .parent_channel import (
    ASSISTANT_TRANSCRIPT,
    CHILD_NAME,
    CHILD_TRANSCRIPT,
    EXIT,
    LEVEL,
    LEVEL_ADJUST,
    PARENT_TOPIC,
    ParentCommand,
    encode_message,
    lag_interim_transcript,
    mark_interrupted_transcript,
    parse_client_telemetry,
    parse_parent_command,
    transcript_message,
)
from .session_context import SessionContext
from .silence import SilenceScheduler, SilenceTracker
from .telemetry import (
    GatewayStartupTracker,
    InteractionQualityCollector,
    StartupChainCollector,
    WastedGenerationTracker,
    elapsed_ms,
)
from .usage import (
    END_AWAY_GOODBYE,
    END_COMPLETED,
    END_ERROR,
    END_PARENT_EXIT,
    END_SESSION_CAP,
    EndReason,
    PriceTable,
    UsageRecord,
    UsageTracker,
    llm_token_totals,
)
from .usage_report import (
    NoopUsageReporter,
    UsageReporter,
    usage_reporter_from_env,
)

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

# --- Low-latency turn handling (ADR-0010, spec 0005) -----------------------
# Starting points for field calibration against the ADR-0008 "turn latency"
# logs. Keep them as constants so on-device tuning does not hunt wiring code.
ENDPOINTING_MIN_DELAY = 0.3
"""Seconds of silence after speech before the child's turn is declared done."""
VAD_MIN_SILENCE_DURATION = 0.3
"""Silero VAD silence before it emits END_OF_SPEECH.

This, not ``ENDPOINTING_MIN_DELAY``, is the real "did the child finish?" gate:
Silero defaults to 0.55 s of silence before ending a speech chunk, and the
``end_of_turn_delay`` metric showed a fixed ~577 ms floor from it. Tightening
it to 0.3 s is the main latency lever; watch the ADR-0008 False Interruption
signal for over-eager end-of-turn while calibrating.
"""
ASR_MAX_SENTENCE_SILENCE_MS = 300
"""Paraformer end-of-sentence silence before it emits the final transcript."""
PREEMPTIVE_MAX_RETRIES = 3
"""Cap on preemptive reply attempts per user turn (stops runaway retries)."""
PREEMPTIVE_MAX_SPEECH_DURATION = 10.0
"""Longest child speech (s) that still triggers preemptive generation."""

# --- Session Cap heads-up ---------------------------------------------------
SESSION_CAP_WARNING_SECONDS = 30.0
"""How long before the Session Cap the child hears a wrap-up heads-up.

The warning is voice-only (no screen countdown); a cap tightened to the day's
last seconds (<= this window) skips it and goes straight to the goodbye.
"""


def build_turn_handling() -> TurnHandlingOptions:
    """Return the low-latency VAD endpointing + conservative barge-in config.

    Preemptive generation (including preemptive TTS) overlaps "is the child
    done?" with "write and synthesize the reply"; a discarded attempt is
    accounted for in the Usage Record. Endpointing is tightened to ~0.3 s.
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
        "endpointing": {
            "mode": "fixed",
            "min_delay": ENDPOINTING_MIN_DELAY,
            "max_delay": 3.0,
        },
        "preemptive_generation": {
            "enabled": True,
            "preemptive_tts": True,
            "max_retries": PREEMPTIVE_MAX_RETRIES,
            "max_speech_duration": PREEMPTIVE_MAX_SPEECH_DURATION,
        },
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
        session_cap_seconds: float | None = None,
        session_context: SessionContext | None = None,
        price_table: PriceTable | None = None,
        clock: Callable[[], float] | None = None,
        usage_reporter: UsageReporter | None = None,
        publisher: Callable[[dict[str, object]], None] | None = None,
        telemetry: StartupChainCollector | None = None,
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
        self._scheduler = SilenceScheduler(
            lifecycle=self._lifecycle,
            sleep=self._sleep,
            is_current=self._silence_is_current,
            agent_is_speaking=self._agent_is_speaking,
            speak=self._speak_silence,
        )
        self._turns_completed = 0
        # Curated fallback lines rotate across turns, not only within a reply.
        self._fallback_offset = 0
        # Conversation items feed two report signals: the assistant reply text
        # and the TTFT sample the latency collector already measures.
        self._latency = latency_collector
        self._report_persisted = False
        # Session Cap: a one-shot deadline armed when the agent enters. Local
        # mode (no session context) passes ``None`` and never ends by duration.
        self._session_cap_seconds = session_cap_seconds
        self._cap_task: asyncio.Task[None] | None = None
        # Usage Record: real LLM tokens plus estimated ASR/TTS cost, built once
        # at session end. The clock is injectable so tests stay deterministic.
        self._clock = clock or time.time
        self._context = session_context or SessionContext()
        self._end_reason: EndReason = END_COMPLETED
        self._usage_record: UsageRecord | None = None
        session_id = (
            profile.session_id if isinstance(profile, SessionIdentity) else ""
        )
        self._usage = UsageTracker(
            context=self._context,
            started_at=self._clock(),
            session_id=str(session_id or ""),
            price_table=price_table,
        )
        # Usage reporting is best-effort and exactly-once at session end.
        self._usage_reporter: UsageReporter = (
            usage_reporter or NoopUsageReporter()
        )
        self._usage_report_started = False
        # Parent Panel data channel (ADR-0005). Publishing is best-effort and
        # injected so tests can observe payloads without a LiveKit room.
        self._publisher: Callable[[dict[str, object]], None] = (
            publisher or self._session_publish
        )
        self._parent_tasks: set[asyncio.Task[None]] = set()
        # The finalized ASR sentence for the current turn; the turn-completed
        # message still carries the complete transcript from the chat message.
        self._final_user_transcript = ""
        # True while ``session.say`` plays proactive speech: its audio may run
        # through ``tts_node`` too, but its transcript line is already sent as
        # a single final message and must not be mirrored as an interim line.
        self._proactive_speaking = False
        # Preemptive reply generation streams through tts_node before the
        # child's turn commits. Its interim transcript is held back until the
        # child's final transcript is published, so the display keeps
        # child -> reply order. Live after a committed turn (and by default,
        # for direct replies).
        self._assistant_interim_live = True
        self._pending_assistant_interim: str | None = None
        # Startup-chain telemetry (ADR-0008): client spans arrive over the
        # parent topic; the entrypoint owns the gateway spans and collector.
        self._telemetry = telemetry
        self._quality = InteractionQualityCollector(
            session_id=str(self._context.session_id or session_id or "")
        )
        # Wasted Generation (ADR-0010): preemptive reply attempts that never
        # landed in a finalized reply, reported with the Usage Record.
        self._waste = WastedGenerationTracker()

    def _session_agent_is_speaking(self) -> bool:
        return self.session.agent_state == "speaking"

    @property
    def current_instruction(self) -> TurnInstruction:
        return self._instruction

    @property
    def session_ending(self) -> bool:
        """True once the agent itself has started ending the session."""
        return self._session_ending

    async def on_enter(self) -> None:
        """Speak the profile's opening greeting after the session starts."""
        if self._instruction.proactive_text:
            await self._say_proactive(self._instruction.proactive_text)
        self._start_session_cap_watch()
        self._publish_level(self._instruction.level)
        self._publish_child_name()

    async def _say_proactive(self, text: str) -> None:
        """Show proactive text in the transcript, then speak and count it.

        Proactive speech (greeting, scaffold, re-prompt, goodbye) is published
        as a final assistant transcript line but never goes through
        ``on_assistant_utterance``: the parent report pairing is unaffected.
        """
        self._publish(transcript_message(ASSISTANT_TRANSCRIPT, text, final=True))
        self._usage.record_tts_characters(len(text))
        self._proactive_speaking = True
        try:
            await self._speaker(text)
        finally:
            self._proactive_speaking = False

    def _start_session_cap_watch(self) -> None:
        """Arm the one-shot Session Cap deadline when the session starts."""
        if self._session_cap_seconds is None or self._session_ending:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._cap_task = loop.create_task(self._session_cap_watch())

    def _cap_warning_delay(self) -> float | None:
        """Seconds until the pre-cap heads-up, or None when there is none.

        Only ``SessionCapWarningAware`` profiles get the warning, and only when
        the cap leaves more than the warning window: a cap already tightened to
        the day's last seconds goes straight to the goodbye.
        """
        cap = self._session_cap_seconds
        if cap is None or not isinstance(self._profile, SessionCapWarningAware):
            return None
        delay = cap - SESSION_CAP_WARNING_SECONDS
        return delay if delay > 0 else None

    async def _session_cap_watch(self) -> None:
        try:
            warning_delay = self._cap_warning_delay()
            cap = self._session_cap_seconds
            if warning_delay is None:
                await self._sleep(cap)  # type: ignore[arg-type]
            else:
                await self._sleep(warning_delay)
                if self._session_ending or self._profile_ended:
                    return
                await self._speak_session_cap_warning()
                if self._session_ending or self._profile_ended:
                    return
                await self._sleep(cap - warning_delay)  # type: ignore[operator]
            if self._session_ending or self._profile_ended:
                return
            await self._speak_session_cap()
        except asyncio.CancelledError:
            return

    async def _speak_session_cap_warning(self) -> None:
        """Ask the profile for its pre-cap heads-up and speak it, never end."""
        instruction: TurnInstruction | None = (
            self._profile.on_session_cap_warning()
            if isinstance(self._profile, SessionCapWarningAware)
            else None
        )
        if instruction is None or not instruction.proactive_text:
            return
        # The warning is a wrap-up only: the Cap goodbye still ends the session.
        await self._apply_and_react(replace(instruction, end_session=False))

    async def _speak_session_cap(self) -> None:
        """Ask the profile for its goodbye, then end the session once."""
        instruction: TurnInstruction | None = (
            self._profile.on_session_cap()
            if isinstance(self._profile, SessionCapAware)
            else None
        )
        if instruction is None:
            # Profiles without the optional hook still end gracefully, with no
            # spoken goodbye but the same end_reason as profiles that have one.
            instruction = replace(
                self._instruction, proactive_text="", end_session=True
            )
        elif not instruction.end_session:
            instruction = replace(instruction, end_session=True)
        await self._apply_and_react(instruction, end_reason=END_SESSION_CAP)

    def _cancel_session_cap_watch(self) -> None:
        task = self._cap_task
        self._cap_task = None
        if task is None or task.done():
            return
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        if task is not current:
            task.cancel()

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        """Forward the finalized utterance, then apply the next instruction.

        This callback only runs for a committed turn, so it is where a real
        barge-in is confirmed. A VAD onset on its own is never forwarded.
        """
        if self._barge_in_pending:
            self._barge_in_pending = False
            response_ms = self._quality.on_barge_in_committed()
            self._profile.on_barge_in()
            if response_ms is not None and isinstance(
                self._profile, InteractionQualityAware
            ):
                self._profile.record_barge_in_response(response_ms)

        transcript = (new_message.text_content or "").strip()
        if not transcript:
            # Fall back to the final ASR sentence if the turn committed with
            # an empty chat message, so an interim line always gets frozen.
            transcript = self._final_user_transcript
        if transcript:
            ended_at = self._silence.speech_ended_at
            if ended_at is None:
                ended_at = self._clock()
            started_at = self._silence.speech_started_at
            if started_at is None:
                started_at = ended_at
            self._usage.record_child_speech(ended_at - started_at)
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
            self._publish(
                transcript_message(CHILD_TRANSCRIPT, transcript, final=True)
            )
        self._final_user_transcript = ""
        # The child's final line is out; now replay any preemptive reply text
        # that arrived before the turn committed and stream the rest live.
        self._assistant_interim_live = True
        pending, self._pending_assistant_interim = (
            self._pending_assistant_interim,
            None,
        )
        if pending:
            self._publish(
                transcript_message(ASSISTANT_TRANSCRIPT, pending, final=False)
            )
        await self.apply_instruction(self._profile.on_turn_end())
        self._turns_completed += 1
        # Measure the child's next silence from the completed turn. This also
        # replaces any window started at VAD speech stop for the same turn.
        self._start_silence_watch()

    def on_user_input_transcribed(
        self, event: UserInputTranscribedEvent
    ) -> None:
        """Publish word-lagged interim child transcripts as ASR revises them.

        ``is_final=True`` only records the sentence; the complete transcript
        is published with ``final=true`` when the turn commits in
        ``on_user_turn_completed``.
        """
        transcript = (event.transcript or "").strip()
        if not transcript:
            return
        if event.is_final:
            self._final_user_transcript = transcript
            return
        lagged = lag_interim_transcript(transcript)
        if not lagged:
            return
        self._publish(transcript_message(CHILD_TRANSCRIPT, lagged, final=False))

    def on_user_state_changed(self, event: UserStateChangedEvent) -> None:
        """Translate LiveKit user-state transitions into seam events."""
        if event.new_state == "speaking" and event.old_state != "speaking":
            # A new child turn starts: hold any preemptive reply transcript
            # until this turn's child final line is published.
            self._assistant_interim_live = False
            self._pending_assistant_interim = None
            # Cancel the pending checkpoints before reporting the resumed gap,
            # so a re-engaging child never receives a goodbye from a stale
            # timer. The gap is still reported for signal classification.
            self._cancel_silence_watch()
            gap = self._silence.speech_started(event.created_at)
            if gap is not None:
                # Classification only: never the proactive timer path. The
                # profile records the actual gap and updates its signals, but
                # cannot speak, re-prompt, rotate the topic or end the session.
                self._profile.observe_silence(gap)
            if self._agent_is_speaking():
                # Candidate only: the profile hears about it once the turn
                # commits in ``on_user_turn_completed``.
                self._barge_in_pending = True
                self._quality.on_barge_in_onset(event.created_at)
        elif event.old_state == "speaking" and event.new_state != "speaking":
            self._silence.speech_stopped(event.created_at)
            if self._turns_completed:
                self._start_silence_watch()

        if event.new_state == "away":
            # Classification only: the timer scheduler is authoritative for
            # proactive speech, so a framework away event can never re-prompt,
            # rotate the topic or end the session. Long gaps are reported too;
            # the tracker reports only the unreported delta of an episode.
            self._profile.observe_silence(
                self._silence.away(event.created_at)
            )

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
                self._usage.record_tts_characters(len(text))
                self._profile.on_assistant_utterance(text)
                self._waste.on_final_reply(text)
                self._sync_waste()
                final_text = (
                    mark_interrupted_transcript(text)
                    if item.interrupted
                    else text
                )
                self._publish(
                    transcript_message(
                        ASSISTANT_TRANSCRIPT, final_text, final=True
                    )
                )

        if self._latency is not None:
            sample = self._latency.on_conversation_item(event)
            if sample is not None:
                self._profile.record_response_latency(sample.ttft_ms)

    def on_agent_false_interruption(
        self, event: AgentFalseInterruptionEvent
    ) -> None:
        """Drop a pending barge-in when the framework resumes the reply.

        ``resumed=True`` means the onset was noise: the turn never committed,
        so it must not reach the profile. It still counts as a False
        Interruption (ADR-0008). ``resumed=False`` leaves the pending flag in
        place for the upcoming committed turn.
        """
        if event.resumed:
            self._barge_in_pending = False
            self._quality.on_false_interruption(resumed=True)
            if isinstance(self._profile, InteractionQualityAware):
                self._profile.on_false_interruption()

    def on_agent_state_changed(self, event: AgentStateChangedEvent) -> None:
        """Measure how fast the agent stopped speaking after a barge-in."""
        if event.old_state == "speaking" and event.new_state != "speaking":
            self._quality.on_agent_stopped_speaking(event.created_at)

    def _start_silence_watch(self) -> None:
        """Start the scaffold and away checkpoints for one silence episode.

        A no-op without a running event loop (plain synchronous unit tests);
        in production the checks run as cancellable background tasks.
        """
        if self._session_ending:
            return
        self._scheduler.start()

    def _cancel_silence_watch(self) -> None:
        """Cancel every pending checkpoint and invalidate in-flight ones."""
        self._scheduler.cancel()

    def _silence_is_current(self, epoch: int) -> bool:
        """True when this episode is still unanswered and no one is speaking."""
        return (
            self._scheduler.epoch_is_current(epoch)
            and not self._session_ending
            and not self._silence.is_speaking
        )

    async def _speak_silence(self, duration: float) -> None:
        """Ask the profile, then apply and speak any proactive instruction."""
        instruction = self._profile.on_silence(duration)
        if instruction is not None:
            await self._apply_and_react(instruction, end_reason=END_AWAY_GOODBYE)

    async def _apply_and_react(
        self, instruction: TurnInstruction, *, end_reason: EndReason = END_COMPLETED
    ) -> None:
        """Apply an instruction first, then speak and optionally end."""
        if self._session_ending:
            return
        if instruction.end_session:
            # Claim the ending before any await: a concurrent end path (a
            # second parent exit, an away goodbye, the Session Cap) must not
            # pass this guard while the goodbye is still being spoken.
            self._session_ending = True
            self._cancel_session_cap_watch()
        await self.apply_instruction(instruction)
        if instruction.proactive_text:
            await self._say_proactive(instruction.proactive_text)
        if instruction.end_session:
            self.end_profile_session(end_reason=end_reason)
            await self._request_session_end()

    def end_profile_session(
        self, *, end_reason: EndReason | None = None
    ) -> dict[str, object] | None:
        """Notify the profile exactly once, then build and persist the report.

        The report is an optional profile capability: a profile without
        ``build_parent_report`` (such as the seam stub) still ends normally,
        and no report is invented for it. The Usage Record is finalized once
        here as well.
        """
        if self._profile_ended:
            return None
        if end_reason is not None:
            self._end_reason = end_reason
        self._profile_ended = True
        self._cancel_session_cap_watch()
        self._profile.on_session_end()
        self._record_session_memo()
        self._usage.mark_ended(self._clock(), self._end_reason)
        self._usage_record = self._usage.build()
        logger.info(
            "usage record: session=%s reason=%s duration=%.1fs tokens=%s",
            self._usage_record["session_id"],
            self._usage_record["end_reason"],
            self._usage_record["duration_seconds"],
            self._usage_record["llm"],
        )
        self._start_usage_report()
        return self.persist_parent_report()

    def _record_session_memo(self) -> None:
        """Attach the profile's optional Session Memo to the Usage Record."""
        if not isinstance(self._profile, SessionMemoAware):
            return
        memo = self._profile.build_session_memo()
        self._usage.record_session_memo(
            topics=memo.get("topics", ()),
            words=memo.get("words", ()),
        )

    def _start_usage_report(self) -> None:
        """Send the Usage Record once, fire-and-forget, when a loop is running."""
        if self._usage_report_started:
            return
        self._usage_report_started = True
        record = self._usage_record
        if record is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._report_usage(record))

    async def _report_usage(self, record: UsageRecord) -> None:
        try:
            await self._usage_reporter.report(record)
        except Exception as error:  # noqa: BLE001 - best-effort reporting
            logger.warning("usage report failed: %s", error)

    def build_usage_record(self) -> UsageRecord:
        """Return this session's Usage Record (final once the session ended)."""
        if self._usage_record is not None:
            return self._usage_record
        return self._usage.build()

    def record_session_usage(self, usage: AgentSessionUsage) -> None:
        """Store the cumulative LLM token totals from a session usage snapshot."""
        prompt, completion = llm_token_totals(usage.model_usage)
        self._usage.record_llm_tokens(
            prompt_tokens=prompt, completion_tokens=completion
        )
        self._waste.on_usage(completion_tokens=completion)
        self._sync_waste()

    def on_session_usage(self, event: SessionUsageUpdatedEvent) -> None:
        """Feed the framework's cumulative session usage into the record."""
        self.record_session_usage(event.usage)

    def on_speech_created(self, event: SpeechCreatedEvent) -> None:
        """Count every reply generation, including discarded preemptive ones."""
        if event.source == "generate_reply":
            self._waste.on_reply_generation()
            self._sync_waste()

    def _sync_waste(self) -> None:
        self._usage.record_wasted_generations(
            count=self._waste.wasted_count,
            tokens_estimated=self._waste.wasted_tokens_estimated,
        )

    def persist_parent_report(self) -> dict[str, object] | None:
        """Build and store the parent report once, if the profile supports it.

        Persistence is log-only unless ``$CC_REPORT_PATH`` or
        ``$CC_REPORT_DIR`` is configured; the gateway never writes report files
        into the repo by default.
        """
        if self._report_persisted:
            return None
        if not isinstance(self._profile, ParentReportAware):
            return None
        self._report_persisted = True
        report = self._profile.build_parent_report()
        persist_parent_report(report)
        return report

    # --- Parent Panel data channel (ADR-0005) -----------------------------

    def _publish(self, payload: dict[str, object]) -> None:
        """Send one Parent Panel message; never allowed to break the session."""
        try:
            self._publisher(payload)
        except Exception as error:  # noqa: BLE001 - best-effort publish
            logger.debug("parent channel publish skipped: %s", error)

    def _session_publish(self, payload: dict[str, object]) -> None:
        """Default publisher: one reliable JSON data packet on the parent topic."""
        room = self.session.room_io.room
        self._schedule(
            room.local_participant.publish_data(
                encode_message(payload),
                reliable=True,
                topic=PARENT_TOPIC,
            )
        )

    def _schedule(self, coroutine: Coroutine[Any, Any, None]) -> None:
        """Run one parent-channel coroutine in the background, logging failures.

        Without a running event loop (plain synchronous unit tests) the
        coroutine is closed and dropped; the session is unaffected.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coroutine.close()
            return
        task = loop.create_task(coroutine)
        self._parent_tasks.add(task)
        task.add_done_callback(self._parent_task_done)

    def on_parent_data(self, data: bytes | str) -> None:
        """Parse one room data packet: client telemetry or a Parent Panel command."""
        client_telemetry = parse_client_telemetry(data)
        if client_telemetry is not None:
            if self._telemetry is not None:
                self._telemetry.record_client_telemetry(client_telemetry)
            return
        command = parse_parent_command(data)
        if command is None:
            logger.info("ignored parent data packet")
            return
        self._schedule(self.handle_parent_command(command))

    def _publish_level(self, level: int) -> None:
        self._publish({"type": LEVEL, "level": level})

    def _publish_child_name(self) -> None:
        """Tell the child screen the child's name from the session context."""
        name = self._context.child.name.strip()
        if name:
            self._publish({"type": CHILD_NAME, "name": name})

    def _parent_task_done(self, task: asyncio.Task[None]) -> None:
        self._parent_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.warning("parent command failed: %s", error)

    async def handle_parent_command(self, command: ParentCommand) -> None:
        """Apply one Parent Panel command (ADR-0005)."""
        if self._session_ending:
            return
        if command.kind == EXIT:
            await self._parent_exit()
        elif command.kind == LEVEL_ADJUST:
            await self._parent_level_adjust(command.delta)

    async def _parent_level_adjust(self, delta: int) -> None:
        if not isinstance(self._profile, ParentCommandAware):
            return
        instruction = self._profile.on_parent_level_adjust(delta)
        await self.apply_instruction(instruction)
        self._publish_level(instruction.level)

    async def _parent_exit(self) -> None:
        if not isinstance(self._profile, ParentCommandAware):
            return
        instruction = self._profile.on_parent_exit()
        await self._apply_and_react(instruction, end_reason=END_PARENT_EXIT)

    async def _session_say(self, text: str) -> None:
        """Default speaker: wait for the fixed text to play out.

        ``add_to_chat_ctx=False`` keeps proactive speech (greeting, scaffold,
        re-prompt, goodbye) out of the conversation item stream, so it can
        never be paired with a child turn in the parent report.
        """
        handle = self.session.say(
            text, allow_interruptions=True, add_to_chat_ctx=False
        )
        await handle

    async def _end_session_and_job(self) -> None:
        """Default ending: close the session, then end the LiveKit job.

        ``AgentSession.shutdown`` alone leaves the job/room alive, so the job
        context must be shut down too (see ``ARCHITECTURE.md`` and
        ``docs/livekit-notes.md``).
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
            mode=self._instruction.guard_mode,
            fallback_offset=self._fallback_offset,
        )
        return self._synthesize_guarded(text, guard, model_settings)

    async def _synthesize_guarded(
        self,
        text: AsyncIterable[str],
        guard: ConstraintGuard,
        model_settings: ModelSettings,
    ) -> AsyncIterator[rtc.AudioFrame]:
        level = self._instruction.level
        streamed: list[str] = []
        started_live = self._assistant_interim_live

        async def mirrored() -> AsyncIterator[str]:
            """Mirror the text fed to TTS into in-progress transcript lines."""
            async for chunk in guard.stream(text):
                if chunk:
                    streamed.append(chunk)
                    if not self._proactive_speaking:
                        current = "".join(streamed)
                        if started_live or self._assistant_interim_live:
                            self._publish(
                                transcript_message(
                                    ASSISTANT_TRANSCRIPT,
                                    current,
                                    final=False,
                                )
                            )
                        else:
                            # Preemptive: wait until the child final is out.
                            self._pending_assistant_interim = current
                yield chunk

        try:
            async for frame in Agent.default.tts_node(
                self, mirrored(), model_settings
            ):
                yield frame
        finally:
            guard.log_summary(level)
            # Remember how many curated fallbacks this turn consumed so the
            # next turn starts on a different line.
            self._fallback_offset += guard.stats.fallbacks

    def _select_engine_for_turn(self) -> None:
        """Point the agent's TTS at the engine for the current instruction."""
        self._tts = self._engine_cache.get(self._instruction.voice)


#: How long the worker waits for room metadata that lands just after connect.
#: Cloud metadata is written atomically with the room (token room config), so
#: it is already present at connect; a grace timeout would only make local
#: open-source mode idle for a second before the greeting (ADR-0010).
ROOM_METADATA_WAIT_SECONDS = 0.0


async def wait_for_room_metadata(
    room: object, *, timeout: float = ROOM_METADATA_WAIT_SECONDS
) -> str:
    """Return the room metadata without idling in local mode.

    Cloud metadata is set with the room configuration, so it is available as
    soon as the agent connects and returns immediately. When it is empty (local
    open-source mode) the default ``timeout`` of 0 returns an empty string
    right away. Callers that expect a metadata event shortly after connect can
    pass a positive ``timeout`` to wait on ``room_metadata_changed``.
    """
    metadata = getattr(room, "metadata", "") or ""
    if metadata or timeout <= 0:
        return metadata
    loop = asyncio.get_running_loop()
    future: asyncio.Future[str] = loop.create_future()

    def _on_changed(old_metadata: str, new_metadata: str) -> None:
        logger.info(
            "room metadata changed: %d -> %d bytes",
            len(old_metadata or ""),
            len(new_metadata or ""),
        )
        if new_metadata and not future.done():
            future.set_result(new_metadata)

    room.on("room_metadata_changed", _on_changed)  # type: ignore[attr-defined]
    try:
        current = getattr(room, "metadata", "") or ""
        if current:
            return current
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            return getattr(room, "metadata", "") or ""
    finally:
        room.off("room_metadata_changed", _on_changed)  # type: ignore[attr-defined]


def finalize_closed_session(
    agent: GatewayAgent,
    usage: AgentSessionUsage | None,
    *,
    request_job_shutdown: Callable[[], None],
) -> None:
    """Finalize usage when the session closes on its own (e.g. participant left).

    A participant disconnect closes the AgentSession but does not run the job
    shutdown callback, so the Usage Record would never be reported. Finalizing
    here is idempotent; when the agent was not already ending the session we
    also ask the job to shut down so the worker is released.
    """
    try:
        if usage is not None:
            agent.record_session_usage(usage)
        agent.end_profile_session()
    finally:
        if not agent.session_ending:
            request_job_shutdown()


class SttOptions(TypedDict):
    """Keyword options passed to the Aliyun STT plugin."""

    language: str
    model: str
    max_sentence_silence: int


def build_stt_options() -> SttOptions:
    """Return the Aliyun STT keyword options (pure, directly testable)."""
    return {
        "language": env_value("ASR_LANGUAGE", "en"),
        "model": env_value("ASR_MODEL", "paraformer-realtime-v2"),
        "max_sentence_silence": ASR_MAX_SENTENCE_SILENCE_MS,
    }


def _make_stt(http_session: aiohttp.ClientSession) -> agents_stt.STT:
    return aliyun.STT(**build_stt_options(), http_session=http_session)


class VadOptions(TypedDict):
    """Keyword options passed to the Silero VAD plugin."""

    min_silence_duration: float


def build_vad_options() -> VadOptions:
    """Return the Silero VAD keyword options (pure, directly testable)."""
    return {"min_silence_duration": VAD_MIN_SILENCE_DURATION}


def _make_vad() -> agents_vad.VAD:
    return silero.VAD.load(**build_vad_options())


def _make_llm() -> llm.LLM:
    return aliyun.LLM(model=env_value("LLM_MODEL", "qwen-plus"))


def _engine_factory(
    http_session: aiohttp.ClientSession,
) -> Callable[[Voice], agents_tts.TTS]:
    # Work around the Aliyun plugin's sentencizer dropping spaces, which makes
    # CosyVoice pronounce fused words. See aliyun_tts_compat.
    patch_aliyun_tts()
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

    http_session = new_http_session()
    engine_cache = TtsEngineCache(_engine_factory(http_session))
    resources = SessionResources(engine_cache, http_session)
    agent: GatewayAgent | None = None
    session: AgentSession[None] | None = None
    telemetry: StartupChainCollector | None = None
    gateway_spans: list[tuple[str, float]] = []
    try:
        connect_started = time.perf_counter()
        await ctx.connect()
        gateway_spans.append(("gateway.ctx_connect", elapsed_ms(connect_started)))
        # Register the data listener before any await so early client telemetry
        # and Parent Panel commands are buffered until the agent exists.
        pending_data: list[bytes | str] = []
        agent_ref: list[GatewayAgent | None] = [None]

        def on_data_received(packet: rtc.DataPacket) -> None:
            if packet.topic != PARENT_TOPIC:
                return
            if agent_ref[0] is None:
                pending_data.append(packet.data)
            else:
                agent_ref[0].on_parent_data(packet.data)

        ctx.room.on("data_received", on_data_received)
        logger.info(
            "room metadata at connect: %d bytes", len(ctx.room.metadata or "")
        )
        # Cloud metadata is set with the room config (present at connect);
        # local open-source mode has none, so this returns without idling.
        metadata_started = time.perf_counter()
        raw_metadata = await wait_for_room_metadata(ctx.room)
        gateway_spans.append(
            ("gateway.wait_room_metadata", elapsed_ms(metadata_started))
        )
        # Room metadata carries the cloud session context (account, child
        # profile, limits). No metadata means local open-source mode.
        profile_started = time.perf_counter()
        context = SessionContext.from_metadata(raw_metadata)
        profile = load_profile(child=context.child)
        instruction = profile.on_session_start()
        gateway_spans.append(
            ("gateway.load_profile", elapsed_ms(profile_started))
        )
        profile_session_id = (
            str(profile.session_id)
            if isinstance(profile, SessionIdentity)
            else ""
        )
        # Match the Usage Record: cloud room metadata wins over a
        # profile-generated id so client / gateway / cloud correlate (ADR-0008).
        session_id = str(context.session_id or profile_session_id or "")
        collector = StartupChainCollector(session_id=session_id, logger=logger)
        telemetry = collector
        for span_name, span_ms in gateway_spans:
            collector.record_gateway_span(span_name, span_ms)
        startup_tracker = GatewayStartupTracker(
            collector,
            greeting_expected=bool(instruction.proactive_text),
            clock=time.perf_counter,
        )
        llm_model = _make_llm()
        session = AgentSession[None](
            stt=_make_stt(http_session),
            llm=llm_model,
            tts=engine_cache.get(instruction.voice),
            vad=_make_vad(),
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
            session_cap_seconds=context.effective_session_cap_seconds,
            session_context=context,
            usage_reporter=usage_reporter_from_env(),
            telemetry=collector,
        )
        def on_session_agent_state_changed(
            event: AgentStateChangedEvent,
        ) -> None:
            if event.new_state == "speaking":
                startup_tracker.on_agent_speaking()

        session.on("agent_state_changed", on_session_agent_state_changed)
        session.on("agent_state_changed", agent.on_agent_state_changed)
        session.on("user_state_changed", agent.on_user_state_changed)
        session.on(
            "agent_false_interruption", agent.on_agent_false_interruption
        )
        session.on("conversation_item_added", agent.on_conversation_item)
        session.on("session_usage_updated", agent.on_session_usage)
        session.on("user_input_transcribed", agent.on_user_input_transcribed)
        session.on("speech_created", agent.on_speech_created)

        # Parent Panel commands and telemetry arrive as room data packets.
        agent_ref[0] = agent
        for buffered in pending_data:
            agent.on_parent_data(buffered)
        pending_data.clear()

        def on_session_close(event: CloseEvent) -> None:
            collector.finish()
            finalize_closed_session(
                agent,
                session.usage,
                request_job_shutdown=lambda: ctx.shutdown(
                    reason="session_closed"
                ),
            )

        session.on("close", on_session_close)

        async def on_shutdown() -> None:
            try:
                collector.finish()
                # Capture the final cumulative LLM usage snapshot before the
                # session closes, then finalize exactly once.
                agent.record_session_usage(session.usage)
                # The agent may already have ended the profile after a goodbye;
                # this guarded call keeps the two shutdown paths from firing it
                # twice.
                agent.end_profile_session()
            finally:
                await resources.close_resources()

        ctx.add_shutdown_callback(on_shutdown)
        # CCmamaEnglish stores no session audio. The agent-side RecorderIO runs
        # its own encoder thread and has crashed natively (SIGSEGV in
        # liblivekit_ffi) on macOS when the child's audio stream starts.
        # Keep traces/logs/transcripts, but disable the audio recorder.
        await session.start(
            room=ctx.room,
            agent=agent,
            record=RecordingOptions(audio=False),
        )
        # session.start returns before the asynchronous on_enter greeting
        # finishes; the tracker ends the chain on the greeting's first frame.
        startup_tracker.on_session_ready()
        logger.info(
            "gateway session started: profile=%s level=%s voice=%s",
            type(profile).__name__,
            instruction.level,
            instruction.voice.voice_id,
        )
    except Exception:
        if telemetry is not None:
            telemetry.finish()
        try:
            if agent is not None:
                if session is not None:
                    agent.record_session_usage(session.usage)
                agent.end_profile_session(end_reason=END_ERROR)
        except Exception:  # noqa: BLE001 - never mask the original error
            logger.exception("failed to finalize usage after session error")
        await resources.close_resources()
        raise


def main() -> None:
    """Console entry point for ``cc-agent dev`` / ``cc-agent start``."""
    load_env_file()
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            # Local health endpoint only; bind loopback unless overridden.
            host=env_value("CC_AGENT_HOST", "127.0.0.1"),
        )
    )


if __name__ == "__main__":
    main()
