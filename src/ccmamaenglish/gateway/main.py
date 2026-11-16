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
from collections.abc import AsyncIterable, Callable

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

logger = logging.getLogger(__name__)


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
    ) -> None:
        super().__init__(
            instructions=instruction.system_prompt,
            tts=engine_cache.get(instruction.voice),
        )
        self._profile = profile
        self._engine_cache = engine_cache
        self._instruction = instruction
        self._speech_started_at: float | None = None
        self._speech_ended_at: float | None = None

    @property
    def current_instruction(self) -> TurnInstruction:
        return self._instruction

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        """Forward the finalized utterance, then apply the next instruction."""
        transcript = (new_message.text_content or "").strip()
        if transcript:
            ended_at = time.time()
            started_at = (
                self._speech_started_at
                if self._speech_started_at is not None
                else ended_at
            )
            self._profile.on_utterance(
                Utterance(
                    transcript=transcript,
                    confidence=new_message.transcript_confidence,
                    start=started_at,
                    end=ended_at,
                )
            )
        await self.apply_instruction(self._profile.on_turn_end())

    def on_user_state_changed(self, event: UserStateChangedEvent) -> None:
        """Translate LiveKit user-state transitions into seam events."""
        if event.new_state == "speaking" and event.old_state != "speaking":
            self._speech_started_at = event.created_at
            self._speech_ended_at = None
            if self.session.agent_state == "speaking":
                self._profile.on_barge_in()
        elif event.old_state == "speaking" and event.new_state != "speaking":
            self._speech_ended_at = event.created_at

        if event.new_state == "away":
            reference = (
                self._speech_ended_at
                or self._speech_started_at
                or event.created_at
            )
            self._profile.on_silence(max(0.0, event.created_at - reference))

    async def apply_instruction(self, instruction: TurnInstruction) -> None:
        """Apply prompt and voice for upcoming replies without restarting."""
        self._instruction = instruction
        await self.update_instructions(instruction.system_prompt)
        self._tts = self._engine_cache.get(instruction.voice)

    def tts_node(
        self,
        text: AsyncIterable[str],
        model_settings: ModelSettings,
    ) -> AsyncIterable[rtc.AudioFrame]:
        """Synthesize with the engine selected by the current instruction."""
        engine = self._engine_cache.get(self._instruction.voice)
        if self._tts is not engine:
            self._tts = engine
        return Agent.default.tts_node(self, text, model_settings)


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
    try:
        session: AgentSession[None] = AgentSession(
            stt=_make_stt(http_session),
            llm=_make_llm(),
            tts=engine_cache.get(instruction.voice),
            vad=silero.VAD.load(),
        )
        agent = GatewayAgent(
            profile=profile,
            instruction=instruction,
            engine_cache=engine_cache,
        )
        session.on("user_state_changed", agent.on_user_state_changed)

        async def on_shutdown() -> None:
            try:
                profile.on_session_end()
            finally:
                await engine_cache.aclose()
                await http_session.close()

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
        await engine_cache.aclose()
        await http_session.close()
        raise


def main() -> None:
    """Console entry point for ``cc-agent dev`` / ``cc-agent start``."""
    load_env_file()
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))


if __name__ == "__main__":
    main()
