"""Shared, audio-free fakes for gateway tests."""

from __future__ import annotations

import asyncio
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


class FixedClock:
    """A clock that returns queued times, repeating the last one."""

    def __init__(self, *times: float) -> None:
        self._times = list(times)

    def __call__(self) -> float:
        if len(self._times) > 1:
            return self._times.pop(0)
        return self._times[0]


class Speaker:
    """Records proactive text passed to the gateway speaker."""

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def __call__(self, text: str) -> None:
        self.spoken.append(text)


class EndRequester:
    """Counts requests to close the session/job."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1


class RecordingPublisher:
    """Captures every Parent Panel message the gateway sends."""

    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def __call__(self, payload: dict[str, object]) -> None:
        self.messages.append(payload)


class ManualSleep:
    """An injectable sleep that only resolves when the test fires it."""

    def __init__(self) -> None:
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        self.delays.append(delay)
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
        raise AssertionError(
            f"no pending sleep for {delay!r}; pending={self.pending()!r}"
        )
