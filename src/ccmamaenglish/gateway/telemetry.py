"""Lightweight instrumentation for startup timing and barge-in naturalness.

ADR-0008 keeps telemetry at structured ``logger.info(..., extra=...)`` lines
so a log collector can later build dashboards without re-instrumenting.

* :class:`StartupChainCollector` records gateway startup spans, merges the
  client's pre-connect spans (delivered over the ``cc-parent`` data channel)
  by ``session_id``, and emits one ``startup chain`` log line.
  :class:`GatewayStartupTracker` drives its ``gateway.session_start`` and
  ``gateway.greeting_first_frame`` spans around ``AgentSession.start``.
* :class:`InteractionQualityCollector` counts False Interruptions and measures
  the barge-in response (user speech onset -> agent stops speaking).
* :class:`WastedGenerationTracker` counts Wasted Generation: reply generations
  started for preemptive generation that never landed as a finalized reply,
  plus a token-difference estimate of what those discarded attempts cost.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable

from .parent_channel import ClientTelemetry

logger = logging.getLogger(__name__)


def elapsed_ms(
    started_at: float, *, clock: Callable[[], float] = time.perf_counter
) -> float:
    """Milliseconds elapsed since ``started_at``, rounded to 0.1 ms."""
    return round(max(0.0, clock() - started_at) * 1000.0, 1)


def _duration_ms(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("duration_ms must be a number")
    duration = float(value)
    if not math.isfinite(duration) or duration < 0:
        raise ValueError(f"duration_ms must be finite and >= 0, got {value!r}")
    return round(duration, 1)


class StartupChainCollector:
    """Collect startup spans from client and gateway, emit one merged log.

    Gateway spans are logged as soon as they are recorded. The merged
    ``startup chain`` line is emitted once both sides are available (client
    telemetry received and gateway startup complete), or by :meth:`finish`
    with ``complete=False`` if the session ends first.
    """

    def __init__(
        self,
        *,
        session_id: str,
        logger: logging.Logger = logger,
    ) -> None:
        self.session_id = session_id
        self._logger = logger
        self._client_spans: dict[str, float] = {}
        self._gateway_spans: dict[str, float] = {}
        self._gateway_complete = False
        self._emitted = False

    @property
    def emitted(self) -> bool:
        return self._emitted

    def record_gateway_span(self, name: str, duration_ms: float) -> None:
        """Record and log one gateway startup span."""
        value = _duration_ms(duration_ms)
        if name in self._gateway_spans:
            return
        self._gateway_spans[name] = value
        self._log_span("gateway", name, value)

    def record_client_telemetry(self, telemetry: ClientTelemetry) -> None:
        """Merge one client telemetry packet; duplicate span names are ignored."""
        if self._emitted:
            return
        known = set(self._client_spans) | set(self._gateway_spans)
        for span in telemetry.spans:
            if span.name in known:
                continue
            value = _duration_ms(span.duration_ms)
            self._client_spans[span.name] = value
            known.add(span.name)
            self._log_span("client", span.name, value)
        self._maybe_emit()

    def mark_gateway_complete(self) -> None:
        """Mark the gateway startup chain finished (greeting first frame)."""
        self._gateway_complete = True
        self._maybe_emit()

    def finish(self) -> None:
        """Emit whatever was collected once, when the session is ending."""
        if not self._emitted:
            self._emit()

    def _log_span(self, source: str, name: str, duration_ms: float) -> None:
        fields = {
            "session_id": self.session_id,
            "source": source,
            "name": name,
            "duration_ms": duration_ms,
        }
        self._logger.info(
            "startup span: %s %s=%.1fms", source, name, duration_ms,
            extra={"startup_span": fields},
        )

    def _maybe_emit(self) -> None:
        if (
            self._emitted
            or not self._gateway_complete
            or not self._client_spans
        ):
            return
        self._emit()

    def _emit(self) -> None:
        spans = [
            {"name": name, "duration_ms": duration, "source": "client"}
            for name, duration in self._client_spans.items()
        ] + [
            {"name": name, "duration_ms": duration, "source": "gateway"}
            for name, duration in self._gateway_spans.items()
        ]
        if not spans:
            return
        fields = {
            "session_id": self.session_id,
            "complete": self._gateway_complete,
            "spans": spans,
        }
        self._logger.info(
            "startup chain: session=%s spans=%s",
            self.session_id,
            spans,
            extra={"startup_chain": fields},
        )
        self._emitted = True


#: Rough characters per LLM token for English reply text (cost estimate only).
CHARS_PER_TOKEN = 4


def estimate_tokens(characters: int) -> int:
    """Rough token estimate from a character count (never exact)."""
    return math.ceil(max(0, characters) / CHARS_PER_TOKEN)


class WastedGenerationTracker:
    """Count Wasted Generation and estimate its token cost (ADR-0010).

    Each ``speech_created`` event with ``source="generate_reply"`` is one reply
    generation attempt (preemptive attempts and the final reply both emit one);
    each finalized assistant reply is one attempt that landed. The difference
    is the wasted count. Wasted tokens are estimated from the billed LLM
    completion tokens minus the tokens in finalized replies (``chars / 4``),
    clamped at zero, because the framework exposes no clean per-attempt token
    count.
    """

    def __init__(self) -> None:
        self._reply_generations = 0
        self._final_replies = 0
        self._final_characters = 0
        self._billed_completion_tokens = 0

    @property
    def reply_generations(self) -> int:
        return self._reply_generations

    @property
    def final_replies(self) -> int:
        return self._final_replies

    @property
    def wasted_count(self) -> int:
        return max(0, self._reply_generations - self._final_replies)

    @property
    def wasted_tokens_estimated(self) -> int:
        return max(
            0,
            self._billed_completion_tokens - estimate_tokens(self._final_characters),
        )

    def on_reply_generation(self) -> None:
        """A reply generation attempt started (preemptive or final)."""
        self._reply_generations += 1

    def on_final_reply(self, text: str) -> None:
        """An assistant reply landed as a finalized conversation item."""
        self._final_replies += 1
        self._final_characters += len(text.strip())

    def on_usage(self, *, completion_tokens: int) -> None:
        """Record the cumulative billed LLM completion tokens so far."""
        self._billed_completion_tokens = max(0, int(completion_tokens))


class GatewayStartupTracker:
    """Record the gateway's ``session_start`` and greeting span.

    ``AgentSession.start`` returns before the asynchronous ``on_enter``
    greeting finishes, so the gateway cannot treat start's return as the end
    of startup. The tracker ends the session-start span when ``session.start``
    returns, then measures ``greeting_first_frame`` until the agent first
    enters the speaking state (the first audio frame).
    """

    def __init__(
        self,
        collector: StartupChainCollector,
        *,
        greeting_expected: bool,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._collector = collector
        self._greeting_expected = greeting_expected
        self._clock = clock
        self._setup_started = clock()
        self._session_ready_at: float | None = None
        self._greeting_started = False

    def on_session_ready(self) -> None:
        """``AgentSession.start`` returned; record its span and arm greeting."""
        self._collector.record_gateway_span(
            "gateway.session_start", elapsed_ms(self._setup_started, clock=self._clock)
        )
        self._session_ready_at = self._clock()
        if not self._greeting_expected:
            self._collector.mark_gateway_complete()
        elif self._greeting_started:
            self._finish_greeting(self._setup_started)

    def on_agent_speaking(self) -> None:
        """The agent entered ``speaking`` (its first audio frame started)."""
        if not self._greeting_expected or self._greeting_started:
            return
        self._greeting_started = True
        if self._session_ready_at is not None:
            self._finish_greeting(self._session_ready_at)

    def _finish_greeting(self, started_at: float) -> None:
        self._collector.record_gateway_span(
            "gateway.greeting_first_frame",
            elapsed_ms(started_at, clock=self._clock),
        )
        self._collector.mark_gateway_complete()


class InteractionQualityCollector:
    """Barge-in naturalness signals: False Interruptions and barge-in speed."""

    def __init__(
        self,
        *,
        session_id: str = "",
        logger: logging.Logger = logger,
    ) -> None:
        self._logger = logger
        self._session_id = session_id
        self._false_interruptions = 0
        self._barge_ins = 0
        self._onset_at: float | None = None
        self._measured_stop_ms: float | None = None
        self._response_samples_ms: list[float] = []

    @property
    def false_interruption_count(self) -> int:
        return self._false_interruptions

    @property
    def barge_in_count(self) -> int:
        return self._barge_ins

    @property
    def response_samples_ms(self) -> tuple[float, ...]:
        return tuple(self._response_samples_ms)

    def on_barge_in_onset(self, at: float) -> None:
        """A VAD onset was heard while the agent was speaking."""
        self._onset_at = float(at)
        self._measured_stop_ms = None

    def on_agent_stopped_speaking(self, at: float) -> None:
        """The agent left the speaking state; measure the barge-in response."""
        if self._onset_at is None:
            return
        delta = max(0.0, float(at) - self._onset_at)
        self._measured_stop_ms = round(delta * 1000.0, 1)

    def on_false_interruption(self, *, resumed: bool) -> None:
        """Count a resumed false interruption and drop the pending onset."""
        if not resumed:
            return
        self._onset_at = None
        self._measured_stop_ms = None
        self._false_interruptions += 1
        fields = {
            "session_id": self._session_id,
            "count": self._false_interruptions,
            "resumed": True,
        }
        self._logger.info(
            "false interruption: count=%d",
            self._false_interruptions,
            extra={"false_interruption": fields},
        )

    def on_barge_in_committed(self) -> float | None:
        """Confirm a real barge-in; returns its response time in ms, if known.

        Only the onset -> agent-stopped-speaking delta is a barge-in response
        time. Without a stop event the commit time includes the child's whole
        utterance and ASR/endpointing, so it is left unmeasured (``None``) and
        does not feed the average.
        """
        response_ms: float | None = self._measured_stop_ms
        self._onset_at = None
        self._measured_stop_ms = None
        self._barge_ins += 1
        if response_ms is not None:
            self._response_samples_ms.append(response_ms)
        fields = {
            "session_id": self._session_id,
            "count": self._barge_ins,
            "response_ms": response_ms,
        }
        self._logger.info(
            "barge-in response: count=%d response_ms=%s",
            self._barge_ins,
            response_ms,
            extra={"barge_in_response": fields},
        )
        return response_ms
