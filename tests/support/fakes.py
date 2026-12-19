"""Shared, audio-free fakes for gateway tests."""

from __future__ import annotations

from typing import Any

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


class RecordingLogger:
    """Captures ``logger.info`` calls so structured fields can be asserted."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, Any]]] = []

    def info(
        self,
        message: str,
        *args: object,
        extra: dict[str, Any] | None = None,
    ) -> None:
        rendered = message % args if args else message
        self.records.append((rendered, dict(extra or {})))

    def with_key(self, key: str) -> list[dict[str, Any]]:
        return [extra[key] for _, extra in self.records if key in extra]
