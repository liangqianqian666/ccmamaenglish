"""LiveKit Agents worker: Silero VAD -> Paraformer -> Qwen -> CosyVoice.

Dependency inversion is enforced here: this module imports only the
``AgentProfile`` seam and its loader. Which business profile runs is decided by
``$AGENT_PROFILE``, so swapping profiles never edits this file.

Run it with the LiveKit CLI::

    cc-agent dev      # hot reload, for the Playground
    cc-agent start    # production worker
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterable, AsyncIterator, Callable

import aiohttp
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    ModelSettings,
    WorkerOptions,
    cli,
    llm,
)
from livekit.agents import stt as agents_stt
from livekit.agents import tts as agents_tts
from livekit.agents.voice.events import UserStateChangedEvent
from livekit.plugins import aliyun, silero

from ..config import (
    DASHSCOPE_VARS,
    env_value,
    load_env_file,
    new_http_session,
    require_env,
)
from ..profiles.base import AgentProfile, TurnInstruction, Utterance, Voice
from ..profiles.loader import load_profile
from .constraints import (
    ConstraintGuard,
    LLMSentenceRewriter,
    SentenceRewriter,
)

logger = logging.getLogger(__name__)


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

    def _session_agent_is_speaking(self) -> bool:
        return self.session.agent_state == "speaking"

    @property
    def current_instruction(self) -> TurnInstruction:
        return self._instruction

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        """Forward the finalized utterance, then apply the next instruction."""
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

    def on_user_state_changed(self, event: UserStateChangedEvent) -> None:
        """Translate LiveKit user-state transitions into seam events."""
        if event.new_state == "speaking" and event.old_state != "speaking":
            gap = self._silence.speech_started(event.created_at)
            if gap is not None:
                self._profile.on_silence(gap)
            if self._agent_is_speaking():
                self._profile.on_barge_in()
        elif event.old_state == "speaking" and event.new_state != "speaking":
            self._silence.speech_stopped(event.created_at)

        if event.new_state == "away":
            self._profile.on_silence(self._silence.away(event.created_at))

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
        )
        agent = GatewayAgent(
            profile=profile,
            instruction=instruction,
            engine_cache=engine_cache,
            rewriter=LLMSentenceRewriter(llm_model),
        )
        session.on("user_state_changed", agent.on_user_state_changed)

        async def on_shutdown() -> None:
            try:
                profile.on_session_end()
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
