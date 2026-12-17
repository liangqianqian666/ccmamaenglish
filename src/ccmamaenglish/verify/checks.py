"""Minimal live calls against each external dependency.

Every check returns a human-readable summary on success and raises on failure.
No fallback or fake success: a missing key is reported, not simulated.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from pathlib import Path
from typing import Protocol

import numpy as np
from livekit import rtc

from ..config import (
    DASHSCOPE_VARS,
    DEFAULT_TTS_VOICE_ID,
    LIVEKIT_VARS,
    env_value,
    new_http_session,
    require_env,
)
from .samples import SAMPLES_DIR, ensure_sample, read_wav, write_wav

FRAME_MS = 100


class AudioSink(Protocol):
    """The slice of VADStream/SpeechStream the push helper needs."""

    def push_frame(self, frame: rtc.AudioFrame) -> None: ...

    def end_input(self) -> None: ...

    async def aclose(self) -> None: ...


async def _push_pcm(
    stream: AudioSink,
    samples: np.ndarray,
    sample_rate: int,
    *,
    pace_seconds: float,
) -> None:
    """Push int16 PCM as 100 ms frames, then mark the input complete."""
    hop = sample_rate * FRAME_MS // 1000
    for offset in range(0, len(samples), hop):
        chunk = samples[offset : offset + hop]
        if len(chunk) < hop:
            chunk = np.pad(chunk, (0, hop - len(chunk)))
        stream.push_frame(rtc.AudioFrame(chunk.tobytes(), sample_rate, 1, hop))
        if pace_seconds:
            await asyncio.sleep(pace_seconds)
    stream.end_input()


async def _finish(consumer: asyncio.Task[None], stream: AudioSink) -> None:
    """Cancel a still-running consumer (error paths included), then close."""
    if not consumer.done():
        consumer.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await consumer
    await stream.aclose()


async def check_vad() -> str:
    """Silero VAD must split a two-utterance recording at its pause."""
    from livekit.agents.vad import VADEventType
    from livekit.plugins import silero

    path = ensure_sample("en")
    samples, sample_rate = read_wav(path)
    # The final utterance has no trailing silence in the file; VAD needs it to
    # emit END_OF_SPEECH, so append one second of silence.
    samples = np.concatenate([samples, np.zeros(sample_rate, dtype=np.int16)])

    vad = silero.VAD.load()
    stream = vad.stream()
    starts: list[float] = []
    ends: list[float] = []

    async def consume() -> None:
        async for event in stream:
            if event.type == VADEventType.START_OF_SPEECH:
                starts.append(event.timestamp)
            elif event.type == VADEventType.END_OF_SPEECH:
                ends.append(event.timestamp)

    consumer = asyncio.create_task(consume())
    try:
        await _push_pcm(stream, samples, sample_rate, pace_seconds=0.001)
        await asyncio.wait_for(consumer, timeout=15)
    finally:
        await _finish(consumer, stream)

    if len(starts) < 2 or len(ends) < 2:
        raise RuntimeError(
            f"VAD found {len(starts)} speech starts and {len(ends)} ends; "
            "expected at least 2 of each (the sample has two utterances)"
        )
    return f"{path.name}: {len(starts)} speech segments, {len(ends)} end markers"


async def check_livekit() -> str:
    """Mint a token with the project credentials and join a room."""
    credentials = require_env(*LIVEKIT_VARS)
    from livekit import api

    room_name = f"cc-verify-{uuid.uuid4().hex[:8]}"
    token = (
        api.AccessToken(
            credentials["LIVEKIT_API_KEY"], credentials["LIVEKIT_API_SECRET"]
        )
        .with_identity("cc-verify")
        .with_name("environment check")
        .with_grants(api.VideoGrants(room_join=True, room=room_name))
        .to_jwt()
    )

    room = rtc.Room()
    await asyncio.wait_for(
        room.connect(credentials["LIVEKIT_URL"], token), timeout=15
    )
    try:
        return f"joined {room_name} at {credentials['LIVEKIT_URL']}"
    finally:
        await room.disconnect()


async def check_asr(
    audio: Path | None = None, language: str | None = None
) -> str:
    """Stream a WAV through Paraformer and require a final transcript."""
    require_env(*DASHSCOPE_VARS)
    from livekit.agents import stt as agents_stt
    from livekit.plugins import aliyun

    path = audio or ensure_sample("en")
    language = language or env_value("ASR_LANGUAGE", "en")
    model = env_value("ASR_MODEL", "paraformer-realtime-v2")
    samples, sample_rate = read_wav(path)
    if sample_rate != 16000:
        raise ValueError(f"{path} must be 16 kHz, got {sample_rate} Hz")

    finals: list[str] = []
    async with new_http_session() as session:
        recognizer = aliyun.STT(
            language=language, model=model, http_session=session
        )
        stream = recognizer.stream()

        async def consume() -> None:
            # Collect until the server finishes the task (the sample contains a
            # pause, so there can be more than one END_OF_SPEECH).
            async for event in stream:
                if (
                    event.type == agents_stt.SpeechEventType.FINAL_TRANSCRIPT
                    and event.alternatives
                ):
                    finals.append(event.alternatives[0].text)

        consumer = asyncio.create_task(consume())
        try:
            await _push_pcm(stream, samples, sample_rate, pace_seconds=FRAME_MS / 1000)
            await asyncio.wait_for(consumer, timeout=20)
        finally:
            await _finish(consumer, stream)

    transcript = " ".join(text.strip() for text in finals if text.strip())
    if not transcript:
        raise RuntimeError(f"Paraformer returned no final transcript for {path.name}")
    return f"{path.name} [{language}] -> {transcript!r}"


async def check_llm() -> str:
    """Require Qwen to stream at least one token."""
    require_env(*DASHSCOPE_VARS)
    from livekit.agents import llm as agents_llm
    from livekit.plugins import aliyun

    model = env_value("LLM_MODEL", "qwen-plus")
    engine = aliyun.LLM(model=model)
    context = agents_llm.ChatContext.empty()
    context.add_message(
        role="user",
        content=(
            "You are a warm English teacher for a five-year-old. "
            "Reply with one short English sentence."
        ),
    )

    text = ""
    first_token_seconds: float | None = None
    started = time.perf_counter()
    try:
        async with engine.chat(chat_ctx=context) as stream:
            async for chunk in stream:
                delta = chunk.delta
                if delta and delta.content:
                    if first_token_seconds is None:
                        first_token_seconds = time.perf_counter() - started
                    text += delta.content
    finally:
        await engine.aclose()

    if not text.strip():
        raise RuntimeError("Qwen returned an empty streamed response")
    latency = (
        f", first token {first_token_seconds * 1000:.0f} ms"
        if first_token_seconds is not None
        else ""
    )
    return f"{model}{latency} -> {text.strip()!r}"


async def check_tts() -> str:
    """Synthesize a sentence with CosyVoice and save it for listening."""
    require_env(*DASHSCOPE_VARS)
    from livekit.plugins import aliyun

    from ..gateway.aliyun_tts_compat import patch_aliyun_tts

    patch_aliyun_tts()
    model = env_value("TTS_MODEL", "cosyvoice-v3-flash")
    voice = env_value("TTS_VOICE", DEFAULT_TTS_VOICE_ID)
    rate = float(env_value("TTS_RATE", "1.0"))
    output = SAMPLES_DIR / "tts_out.wav"

    pcm = bytearray()
    frames = 0
    first_audio_seconds: float | None = None
    async with new_http_session() as session:
        engine = aliyun.TTS(
            model=model, voice=voice, rate=rate, http_session=session
        )
        sample_rate = engine.sample_rate
        # This plugin version implements only the streaming API; synthesize()
        # intentionally raises NotImplementedError.
        stream = engine.stream()
        started = time.perf_counter()
        try:
            stream.push_text("Hello! It's a red apple. Do you like apples?")
            stream.end_input()
            async for audio in stream:
                if first_audio_seconds is None:
                    first_audio_seconds = time.perf_counter() - started
                pcm.extend(audio.frame.data)
                frames += 1
        finally:
            await stream.aclose()
            await engine.aclose()

    if not pcm:
        raise RuntimeError("CosyVoice returned no audio frames")
    write_wav(output, bytes(pcm), sample_rate)
    latency = (
        f", first audio {first_audio_seconds * 1000:.0f} ms"
        if first_audio_seconds is not None
        else ""
    )
    return (
        f"{model}/{voice} at {rate}x{latency}: {frames} frames, "
        f"{len(pcm) / 2 / sample_rate:.1f} s -> {output}"
    )
