"""Gateway-side silence timing: observation and the proactive checkpoints.

The gateway owns *when* to look; the profile owns *what* to say. This module
keeps both timing helpers out of ``gateway/main.py`` so the agent stays an
event bridge:

* :class:`SilenceTracker` derives non-overlapping gaps from user-state
  transitions. Every report is a delta, so an ongoing absence reported by a
  framework ``away`` event and then by its speech onset is never counted twice.
* :class:`SilenceScheduler` runs the two cancellable 2.5s/30s checkpoints. It
  never speaks directly; it calls the injected ``speak`` callback, which asks
  the profile's proactive ``on_silence`` and applies the returned instruction.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from ..profiles.base import SessionLifecycleConfig


class SilenceTracker:
    """Derive observed silence durations from user speech-state transitions.

    Silence *policy* (how long counts as a prompt, a stuck signal, or session
    end) belongs to the profile, not to the gateway.
    """

    def __init__(self) -> None:
        self._speech_started_at: float | None = None
        self._speech_ended_at: float | None = None
        self._reported_gap = 0.0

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
        """Record a speech onset and return the unreported gap since last speech.

        ``None`` for the first turn, or when an away event already reported the
        same interval.
        """
        gap: float | None = None
        if self._speech_started_at is not None and self._speech_ended_at is not None:
            full_gap = max(0.0, at - self._speech_ended_at)
            gap = max(0.0, full_gap - self._reported_gap)
        self._speech_started_at = at
        self._speech_ended_at = None
        self._reported_gap = 0.0
        return gap if gap else None

    def speech_stopped(self, at: float) -> None:
        self._speech_ended_at = at
        self._reported_gap = 0.0

    def away(self, at: float) -> float:
        """Report the not-yet-reported silence since the last speech ended."""
        reference = self._speech_ended_at
        if reference is None:
            reference = self._speech_started_at
        if reference is None:
            reference = at
        full_gap = max(0.0, at - reference)
        delta = max(0.0, full_gap - self._reported_gap)
        self._reported_gap = full_gap
        return delta


class SilenceScheduler:
    """Run the scaffold and away checkpoints for one silence episode.

    A ``start`` call cancels any previous episode and creates two cancellable
    tasks. The epoch invalidates in-flight tasks so a checkpoint that wakes up
    after its episode ended can never speak. ``start`` is a no-op without a
    running event loop, which keeps synchronous unit tests simple.
    """

    def __init__(
        self,
        *,
        lifecycle: SessionLifecycleConfig,
        sleep: Callable[[float], Awaitable[None]],
        is_current: Callable[[int], bool],
        agent_is_speaking: Callable[[], bool],
        speak: Callable[[float], Awaitable[None]],
    ) -> None:
        self._lifecycle = lifecycle
        self._sleep = sleep
        self._is_current = is_current
        self._agent_is_speaking = agent_is_speaking
        self._speak = speak
        self._scaffold_task: asyncio.Task[None] | None = None
        self._away_task: asyncio.Task[None] | None = None
        self._epoch = 0

    def start(self) -> None:
        """Start both checkpoints, replacing any previous episode."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.cancel()
        epoch = self._epoch
        self._scaffold_task = loop.create_task(self._scaffold_watch(epoch))
        self._away_task = loop.create_task(self._away_watch(epoch))

    def cancel(self) -> None:
        """Cancel every pending checkpoint and invalidate in-flight ones."""
        self._epoch += 1
        scaffold, away = self._scaffold_task, self._away_task
        self._scaffold_task = None
        self._away_task = None
        for task in (scaffold, away):
            if task is not None and not task.done():
                task.cancel()

    def epoch_is_current(self, epoch: int) -> bool:
        """True when ``epoch`` still belongs to the active silence episode."""
        return epoch == self._epoch

    async def _scaffold_watch(self, epoch: int) -> None:
        """At the scaffold threshold, offer a gentle prompt (never an end)."""
        try:
            await self._sleep(self._lifecycle.scaffold_silence_seconds)
            if not self._is_current(epoch) or self._agent_is_speaking():
                return
            await self._speak(self._lifecycle.scaffold_silence_seconds)
        except asyncio.CancelledError:
            return

    async def _away_watch(self, epoch: int) -> None:
        """Silence Auto-End: ask once at the away threshold, then arm goodbye."""
        try:
            await self._sleep(self._lifecycle.away_silence_seconds)
            if not self._is_current(epoch):
                return
            # The scaffold checkpoint is long past; drop a stalled duplicate.
            self._cancel_scaffold_task()
            await self._speak(self._lifecycle.away_silence_seconds)
            if not self._is_current(epoch):
                return
            # Re-prompt spoken. Wait the shorter grace window; a speech onset
            # cancels this task before it can say goodbye. The profile still
            # receives the away threshold as the duration marker, so it knows
            # this is the second unanswered away checkpoint.
            await self._sleep(self._lifecycle.away_grace_seconds)
            if not self._is_current(epoch):
                return
            await self._speak(self._lifecycle.away_silence_seconds)
        except asyncio.CancelledError:
            return

    def _cancel_scaffold_task(self) -> None:
        task = self._scaffold_task
        self._scaffold_task = None
        if task is not None and not task.done():
            task.cancel()
