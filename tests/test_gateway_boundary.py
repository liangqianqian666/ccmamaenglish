"""Dependency-inversion guardrails and the small gateway-side helpers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ccmamaenglish.gateway.main import TtsEngineCache
from ccmamaenglish.profiles.base import Voice

GATEWAY_DIR = (
    Path(__file__).resolve().parents[1] / "src" / "ccmamaenglish" / "gateway"
)


def test_gateway_sources_never_name_a_concrete_profile() -> None:
    sources = {path: path.read_text() for path in GATEWAY_DIR.rglob("*.py")}

    assert sources, "expected gateway source files"
    forbidden = (
        "StubProfile",
        "ChildEnglishProfile",
        "profiles.stub",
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


class FakeEngine:
    def __init__(self, voice: Voice) -> None:
        self.voice = voice
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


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
