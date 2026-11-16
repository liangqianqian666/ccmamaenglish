"""Dependency-inversion guardrails and the small gateway-side helpers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from livekit.agents import AgentSession

from ccmamaenglish.gateway.main import (
    AEC_WARMUP_DURATION,
    SessionResources,
    SilenceTracker,
    TtsEngineCache,
    build_turn_handling,
)
from ccmamaenglish.profiles.base import Voice
from tests.support.fakes import FakeEngine

GATEWAY_DIR = (
    Path(__file__).resolve().parents[1] / "src" / "ccmamaenglish" / "gateway"
)


def test_gateway_sources_never_name_a_concrete_profile() -> None:
    sources = {path: path.read_text() for path in GATEWAY_DIR.rglob("*.py")}

    assert sources, "expected gateway source files"
    forbidden = (
        "StubProfile",
        "EchoProfile",
        "ChildEnglishProfile",
        "profiles.stub",
        "profiles.echo",
        "profiles.child_english",
    )
    for path, source in sources.items():
        for token in forbidden:
            assert token not in source, f"{path.name} references concrete profile {token}"


def test_gateway_only_imports_the_seam_and_loader() -> None:
    combined = "\n".join(
        path.read_text() for path in GATEWAY_DIR.rglob("*.py")
    )

    assert "from ..profiles.base import" in combined
    assert "from ..profiles.loader import" in combined


def test_silence_tracker_reports_nothing_for_the_first_turn() -> None:
    tracker = SilenceTracker()

    gap = tracker.speech_started(10.0)

    assert gap is None
    assert tracker.speech_started_at == 10.0
    assert tracker.speech_ended_at is None


def test_silence_tracker_measures_the_gap_between_turns() -> None:
    tracker = SilenceTracker()

    assert tracker.speech_started(10.0) is None
    tracker.speech_stopped(12.0)

    assert tracker.speech_started(15.0) == 3.0
    assert tracker.speech_started_at == 15.0
    assert tracker.speech_ended_at is None


def test_silence_tracker_measures_away_from_the_last_speech_end() -> None:
    tracker = SilenceTracker()

    tracker.speech_started(10.0)
    tracker.speech_stopped(12.0)

    assert tracker.away(40.0) == 28.0


def test_silence_tracker_measures_away_without_any_speech_as_zero() -> None:
    tracker = SilenceTracker()

    assert tracker.away(40.0) == 0.0


def test_silence_tracker_treats_a_zero_timestamp_as_real() -> None:
    tracker = SilenceTracker()

    tracker.speech_started(0.0)

    assert tracker.away(5.0) == 5.0


def test_tts_engine_cache_reuses_one_engine_per_voice_triple() -> None:
    created: list[FakeEngine] = []

    def factory(voice: Voice) -> Any:
        engine = FakeEngine(voice)
        created.append(engine)
        return engine

    cache = TtsEngineCache(factory)
    first = Voice("voice-a", speed=0.8, pitch=1.0)
    second = Voice("voice-b", speed=0.8, pitch=1.0)

    assert cache.get(first) is cache.get(Voice("voice-a", speed=0.8, pitch=1.0))
    assert cache.get(second) is not cache.get(first)
    assert len(created) == 2

    asyncio.run(cache.aclose())

    assert all(engine.closed for engine in created)


class FakeHttpSession:
    def __init__(self) -> None:
        self.close_count = 0

    async def close(self) -> None:
        self.close_count += 1


def test_ticket_03_barge_in_config_reaches_the_session() -> None:
    async def run() -> None:
        session = AgentSession(
            vad=None,
            aec_warmup_duration=AEC_WARMUP_DURATION,
            turn_handling=build_turn_handling(),
        )
        try:
            interruption = session.options.interruption
            assert interruption["enabled"] is True
            assert interruption["mode"] == "vad"
            assert interruption["min_duration"] == 0.20
            assert interruption["min_words"] == 1
            assert interruption["false_interruption_timeout"] == 2.0
            assert interruption["resume_false_interruption"] is True
            assert interruption["discard_audio_if_uninterruptible"] is True
            assert session.options.aec_warmup_duration == 0.0
            assert session.turn_detection == "vad"
        finally:
            await session.aclose()

    asyncio.run(run())


def test_session_resources_close_resources_exactly_once() -> None:
    created: list[FakeEngine] = []

    def factory(voice: Voice) -> FakeEngine:
        engine = FakeEngine(voice)
        created.append(engine)
        return engine

    cache = TtsEngineCache(factory)
    cache.get(Voice("voice-a"))
    http_session = FakeHttpSession()
    resources = SessionResources(cache, http_session)  # type: ignore[arg-type]

    asyncio.run(resources.close_resources())
    asyncio.run(resources.close_resources())

    assert [engine.close_count for engine in created] == [1]
    assert http_session.close_count == 1
