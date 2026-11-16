"""Shared, audio-free fakes for gateway tests."""

from __future__ import annotations

from ccmamaenglish.profiles.base import Voice


class FakeEngine:
    """A stand-in TTS engine that records the voice and whether it was closed."""

    def __init__(self, voice: Voice) -> None:
        self.voice = voice
        self.closed = False
        self.close_count = 0

    async def aclose(self) -> None:
        self.closed = True
        self.close_count += 1
