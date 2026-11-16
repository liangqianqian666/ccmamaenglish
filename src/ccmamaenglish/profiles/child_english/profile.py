"""Orchestrator for the child-English profile.

This class is the only place that ties the submodules together: it resolves the
initial level from age or an override, asks ``constraint_cards`` for the card
and prompt, asks ``voice_config`` for the turn's voice, delegates turn signals
plus auto-upgrades to ``signal_classifier``, and delegates topic following plus
cold-start activities to ``topic_engine``. The single-responsibility submodules
never import each other's internals.

Topics and difficulty stay orthogonal: only ``topic_engine`` decides the hint,
and only ``constraint_cards`` / ``voice_config`` decide the level layer. Ticket
09 extends this same unchanged ``AgentProfile`` seam with the scaffolding
ladder, reusing :meth:`ChildEnglishProfile.reprompt`. Ticket 10 adds the
session lifecycle: a proactive opening greeting, a thinking-pause scaffold, and
a long-silence re-prompt followed by a gentle goodbye, all through the optional
``TurnInstruction`` returned by ``on_silence``.
"""

from __future__ import annotations

import logging
import os
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from ..base import (
    MAX_LEVEL,
    MIN_LEVEL,
    ConstraintCard,
    Mode,
    SessionLifecycleConfig,
    TurnInstruction,
    Utterance,
    validate_level,
)
from .constraint_cards import ConstraintBook, load_constraint_book
from .report import ReportConfig, build_parent_report
from .scaffolding import (
    Intervention,
    LadderStep,
    NO_INTERVENTION,
    ScaffoldingLadder,
)
from .signal_classifier import (
    LevelChangeEvent,
    SilenceRecord,
    SignalClassifier,
    SignalConfig,
    TurnRecord,
    TurnSignal,
)
from .topic_engine import ActivityPool, TopicEngine
from .voice_config import DEFAULT_VOICE_CONFIG, VoiceConfig

logger = logging.getLogger(__name__)

DEFAULT_AGE = 5
DEFAULT_CHILD_ID = "default-child"
AGE_ENV = "CC_CHILD_AGE"
LEVEL_OVERRIDE_ENV = "CC_INITIAL_LEVEL_OVERRIDE"
STATE_VERSION = 1

_WORD_RE = re.compile(r"[A-Za-z]+")

# Fixed, deterministic texts. Every line stays inside the level's
# ``max_sentence_length`` (including the topic words) so proactive speech obeys
# the same simple-English budget as an LLM reply. ``{key}`` is one activity word
# and ``{topic}`` is the full cold-start topic.
_GREETING_TEMPLATES: dict[int, str] = {
    1: "Hi! {Key}!",
    2: "Hi! Let's do {key}.",
    3: "Hi! Let's talk about {topic}.",
    4: "Hello! Let's talk about {topic} today.",
    5: "Hi there! Let's talk about {topic} today. What do you like?",
}
_SCAFFOLD_TEXTS: dict[int, str] = {
    1: "Take time. Try again.",
    2: "Take your time. Try again.",
    3: "Take your time. Can you try it?",
    4: "Take your time. Can you try again?",
    5: "Take your time. Can you tell me more?",
}
_REPROMPT_TEMPLATES: dict[int, str] = {
    1: "New game! {Key}?",
    2: "New game! Let's play {key}.",
    3: "Let's try something new. {topic}?",
    4: "Let's try something new. Tell me about {topic}.",
    5: "Let's try something new. Tell me about {topic} now.",
}
_GOODBYE_TEXTS: dict[int, str] = {
    1: "Bye bye! Good job!",
    2: "Bye bye! You did great.",
    3: "Bye bye! You did a great job.",
    4: "Bye bye! You did a great job today.",
    5: "Goodbye! You did a great job today. See you soon.",
}


def _env_int(name: str) -> int | None:
    """Read an optional integer environment variable.

    Returns ``None`` when unset or empty. A non-integer value is a configuration
    error, surfaced with the variable name rather than silently defaulted.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _resolve_age(age: int | None) -> int:
    value = _env_int(AGE_ENV) if age is None else age
    return DEFAULT_AGE if value is None else value


def _resolve_override(initial_level_override: int | None) -> int | None:
    value = (
        _env_int(LEVEL_OVERRIDE_ENV)
        if initial_level_override is None
        else initial_level_override
    )
    if value is not None:
        validate_level(value)
    return value


class ChildEnglishProfile:
    """Level-constrained child English coach behind the AgentProfile seam."""

    def __init__(
        self,
        *,
        age: int | None = None,
        initial_level_override: int | None = None,
        constraint_book: ConstraintBook | None = None,
        activity_pool: ActivityPool | None = None,
        voice_config: VoiceConfig = DEFAULT_VOICE_CONFIG,
        signal_config: SignalConfig | None = None,
        lifecycle_config: SessionLifecycleConfig | None = None,
        clock: Callable[[], float] | None = None,
        mode: Mode = "immersion",
        topic_hint: str = "",
        session_id: str | None = None,
        child_id: str = DEFAULT_CHILD_ID,
        report_config: ReportConfig | None = None,
    ) -> None:
        self._book = constraint_book or load_constraint_book()
        self._age = _resolve_age(age)
        # Validate age even when an override pins the level: a bad age in the
        # environment should fail loudly, not sit dormant until the override
        # is removed.
        age_level = self._book.level_for_age(self._age)
        override = _resolve_override(initial_level_override)
        initial_level = override if override is not None else age_level
        self._initial_level = initial_level
        self._signals = SignalClassifier(
            config=signal_config, initial_level=initial_level
        )
        self._voice_config = voice_config
        self._lifecycle = lifecycle_config or SessionLifecycleConfig.from_env()
        self._clock = clock or time.time
        self._mode = mode
        self._topics = TopicEngine(pool=activity_pool, initial_topic=topic_hint)
        self._ladder = ScaffoldingLadder()
        self._pending: Intervention = NO_INTERVENTION
        self._session_started_at: float | None = None
        self._session_ended_at: float | None = None
        self._session_ended = False
        self._session_id = session_id or uuid.uuid4().hex
        self._child_id = child_id
        self._report_config = report_config or ReportConfig()
        # Report-only state. Assistant replies arrive as a notification and are
        # paired with the child turn they answered; latency samples are fed by
        # the gateway from its existing TTFT collector.
        self._assistant_texts: list[str] = []
        self._ai_text_by_seq: dict[int, str] = {}
        self._turn_meta: dict[int, dict[str, object]] = {}
        self._latency_samples: list[float] = []
        self._parent_decision: str | None = None
        self._parent_applied_at: float | None = None
        # Set after the first away-threshold silence has re-prompted the child.
        # Any finalized child utterance clears it, so a re-engaged child can
        # never be sent the goodbye that follows an unanswered re-prompt.
        self._away_reprompted = False

    @property
    def age(self) -> int:
        """The configured child age (used to derive the starting level)."""
        return self._age

    @property
    def level(self) -> int:
        """The current level, upgraded by the signal classifier."""
        return self._signals.level

    @property
    def level_changes(self) -> tuple[LevelChangeEvent, ...]:
        """Ordered level transitions (ticket 11 reads this)."""
        return self._signals.level_changes

    @property
    def last_signal(self) -> TurnSignal | None:
        """The most recent turn/silence classification (ticket 11 reads this)."""
        return self._signals.last_signal

    @property
    def turns(self) -> tuple[TurnRecord, ...]:
        """Ordered per-turn classification history (ticket 11 reads this)."""
        return self._signals.turns

    @property
    def silences(self) -> tuple[SilenceRecord, ...]:
        """Ordered silence history (ticket 11 reads this)."""
        return self._signals.silences

    @property
    def stuck_count(self) -> int:
        """Help requests plus stuck turns/silences (ticket 11 reads this)."""
        return self._signals.stuck_count

    @property
    def ladder_step(self) -> LadderStep:
        """The current scaffolding rung 0-3 (ticket 11 reads this)."""
        return self._ladder.step

    @property
    def scaffold_count(self) -> int:
        """How many scaffolding interventions fired (ticket 11 reads this)."""
        return self._ladder.scaffold_count

    @property
    def session_started_at(self) -> float | None:
        """Injected-clock time of ``on_session_start`` (ticket 11 reads this)."""
        return self._session_started_at

    @property
    def session_ended_at(self) -> float | None:
        """Injected-clock time of the first ``on_session_end`` (ticket 11)."""
        return self._session_ended_at

    @property
    def session_ended(self) -> bool:
        """True once ``on_session_end`` has been observed (ticket 11 reads this)."""
        return self._session_ended

    @property
    def session_id(self) -> str:
        """The report's session identifier (generated when not configured)."""
        return self._session_id

    @property
    def child_id(self) -> str:
        """The report's child identifier (single-child MVP default)."""
        return self._child_id

    @property
    def initial_level(self) -> int:
        """The level the session started at, before upgrades or downgrades."""
        return self._initial_level

    @property
    def latency_samples(self) -> tuple[float, ...]:
        """Reported first-response latencies in milliseconds."""
        return tuple(self._latency_samples)

    def on_session_start(self) -> TurnInstruction:
        """Start the session with a proactive greeting that seeds an activity."""
        if self._session_started_at is None:
            self._session_started_at = self._clock()
        self._topics.cold_start()
        instruction = self._instruction()
        logger.info(
            "session start: level=%d topic=%r age=%d",
            instruction.level,
            instruction.topic_hint,
            self._age,
        )
        return replace(
            instruction,
            proactive_text=self._greeting_text(instruction.topic_hint),
        )

    def on_utterance(self, utterance: Utterance) -> None:
        """Follow the child's topic, then classify and auto-upgrade the turn."""
        # The child is back: an unanswered re-prompt is no longer "unanswered",
        # so the next away silence starts the re-prompt cycle from the top.
        self._away_reprompted = False
        previous_topic = self._topics.topic
        self._topics.on_utterance(utterance.transcript)
        if self._topics.topic != previous_topic:
            logger.info(
                "topic follow: %r -> %r", previous_topic, self._topics.topic
            )
        level_before = self.level
        signal = self._signals.on_utterance(utterance)
        if self.level != level_before:
            logger.info(
                "level auto-upgrade: %d -> %d (turn %d)",
                level_before,
                self.level,
                self._signals.turns[-1].seq,
            )
        # The reply's mode/level are refined by ``on_turn_end`` once the
        # pending ladder intervention is known; this is a safe fallback for a
        # turn that never receives one.
        self._turn_meta[self._signals.turns[-1].seq] = {
            "ai_mode": self._mode,
            "ai_level": self.level,
        }
        self._record_signal(signal)

    def on_silence(self, duration: float) -> TurnInstruction | None:
        """Classify silence and return proactive speech when it calls for it.

        Below the scaffold threshold the silence is only observed. A thinking
        pause returns a gentle scaffold prompt without touching the level. An
        away-threshold silence returns one re-prompt; a second unanswered away
        silence returns a goodbye with ``end_session=True``. Any finalized
        child utterance resets the away/re-prompt state in ``on_utterance``.
        """
        signal = self._signals.on_silence(duration)
        self._record_signal(signal)
        if self._session_ended:
            return None

        if duration >= self._lifecycle.away_silence_seconds:
            if self._away_reprompted:
                instruction = replace(
                    self._instruction(),
                    proactive_text=self._goodbye_text(),
                    end_session=True,
                )
            else:
                self._away_reprompted = True
                instruction = replace(
                    self.reprompt(),
                    proactive_text=self._reprompt_text(),
                )
        elif duration >= self._lifecycle.scaffold_silence_seconds:
            instruction = replace(
                self._instruction(),
                proactive_text=self._scaffold_text(),
            )
        else:
            return None

        logger.info(
            "silence %.1fs -> proactive=%r end_session=%s",
            duration,
            instruction.proactive_text,
            instruction.end_session,
        )
        return instruction

    def on_barge_in(self) -> None:
        """Barge-in policy lands with the scaffolding ladder (ticket 09)."""
        logger.info("barge-in observed")

    def on_turn_end(self) -> TurnInstruction:
        instruction = self._instruction(self._pending)
        if self._signals.turns:
            # Record the reply's actual mode and level: the ladder intervention
            # decides the former and an auto-upgrade may just have changed the
            # latter.
            self._turn_meta[self._signals.turns[-1].seq] = {
                "ai_mode": instruction.mode,
                "ai_level": instruction.level,
            }
        self._pending = NO_INTERVENTION
        return instruction

    def on_assistant_utterance(self, text: str) -> None:
        """Pair one finalized assistant reply with the preceding child turn."""
        cleaned = text.strip()
        if not cleaned:
            return
        self._assistant_texts.append(cleaned)
        if self._signals.turns:
            seq = self._signals.turns[-1].seq
            existing = self._ai_text_by_seq.get(seq)
            self._ai_text_by_seq[seq] = (
                f"{existing} {cleaned}" if existing else cleaned
            )

    def record_response_latency(self, latency_ms: float) -> None:
        """Record one measured first-response latency sample, in milliseconds."""
        if isinstance(latency_ms, bool) or not isinstance(latency_ms, (int, float)):
            raise TypeError("latency_ms must be a number")
        if latency_ms < 0:
            raise ValueError("latency_ms must not be negative")
        self._latency_samples.append(float(latency_ms))

    def apply_parent_decision(self, decision: str, *, at: float | None = None) -> None:
        """Record the parent's keep/downgrade decision for this session.

        ``downgrade`` lowers the level one rung (floor L1) and records a
        ``parent_downgrade`` event. Repeating the same decision is a no-op, so
        a double-submitted request can never double-downgrade.
        """
        if decision not in ("keep", "downgrade"):
            raise ValueError(
                f"decision must be 'keep' or 'downgrade', got {decision!r}"
            )
        applied_at = self._clock() if at is None else float(at)
        if decision == "downgrade" and self._parent_decision != "downgrade":
            self._signals.record_parent_downgrade(applied_at)
        self._parent_decision = decision
        self._parent_applied_at = applied_at

    def build_parent_report(self) -> dict[str, object]:
        """Build the single JSON parent-report snapshot for this session.

        Finalizes the session end time (idempotently) first, so a caller never
        has to remember the ordering. The report contains text and metrics
        only; no audio is ever collected.
        """
        self.on_session_end()
        turns = self._signals.turns
        ai_texts: list[str] = []
        ai_modes: list[Mode] = []
        ai_levels: list[int] = []
        for turn in turns:
            meta = self._turn_meta.get(turn.seq, {})
            ai_texts.append(self._ai_text_by_seq.get(turn.seq, ""))
            ai_modes.append(_mode(meta.get("ai_mode"), self._mode))
            ai_levels.append(_level(meta.get("ai_level"), self.level))

        return build_parent_report(
            session_id=self._session_id,
            child_id=self._child_id,
            started_at=self._session_started_at,
            ended_at=self._session_ended_at,
            initial_level=self._initial_level,
            final_level=self.level,
            turns=turns,
            silences=self._signals.silences,
            level_changes=self._signals.level_changes,
            stuck_count=self._signals.stuck_count,
            scaffold_count=self._ladder.scaffold_count,
            latency_samples=self._latency_samples,
            ai_texts=ai_texts,
            ai_modes=ai_modes,
            ai_levels=ai_levels,
            vocab_pool=self._book.card(self.level).vocabulary,
            parent_decision=self._parent_decision,
            parent_applied_at=self._parent_applied_at,
            config=self._report_config,
        )

    def dump_state(self) -> dict[str, object]:
        """Serialize the whole session into a JSON-serializable snapshot."""
        return {
            "version": STATE_VERSION,
            "session_id": self._session_id,
            "child_id": self._child_id,
            "age": self._age,
            "initial_level": self._initial_level,
            "mode": self._mode,
            "voice": {
                "voice_id": self._voice_config.voice_id,
                "pitch": self._voice_config.pitch,
                "speed_by_level": {
                    str(level): speed
                    for level, speed in self._voice_config.speed_by_level.items()
                },
            },
            "lifecycle": {
                "scaffold_silence_seconds": (
                    self._lifecycle.scaffold_silence_seconds
                ),
                "away_silence_seconds": self._lifecycle.away_silence_seconds,
            },
            "report_config": self._report_config.to_dict(),
            "signals": self._signals.dump_state(),
            "ladder": self._ladder.dump_state(),
            "topics": self._topics.dump_state(),
            "pending": {
                "step": int(self._pending.step),
                "mode": self._pending.mode,
                "prompt_hint": self._pending.prompt_hint,
                "reset_topic": self._pending.reset_topic,
            },
            "away_reprompted": self._away_reprompted,
            "session": {
                "started_at": self._session_started_at,
                "ended_at": self._session_ended_at,
                "ended": self._session_ended,
            },
            "assistant_texts": list(self._assistant_texts),
            "ai_text_by_seq": {
                str(seq): text for seq, text in self._ai_text_by_seq.items()
            },
            "turn_meta": {
                str(seq): dict(meta) for seq, meta in self._turn_meta.items()
            },
            "latency_samples": list(self._latency_samples),
            "parent": {
                "decision": self._parent_decision,
                "applied_at": self._parent_applied_at,
            },
        }

    @classmethod
    def load_state(
        cls,
        data: Mapping[str, Any],
        *,
        clock: Callable[[], float] | None = None,
    ) -> ChildEnglishProfile:
        """Restore a snapshot from :meth:`dump_state` into a new profile.

        The restored profile continues the same session: level, history, ladder
        cursor, topic, pending intervention, reply pairing, latency samples and
        the parent decision all survive the JSON round-trip.
        """
        if not isinstance(data, Mapping):
            raise TypeError("state must be a mapping")
        if int(data.get("version", 0)) != STATE_VERSION:
            raise ValueError(
                f"unsupported state version: {data.get('version')!r}"
            )

        voice = data.get("voice", {})
        lifecycle = data.get("lifecycle", {})
        if not isinstance(voice, Mapping) or not isinstance(lifecycle, Mapping):
            raise ValueError("state voice/lifecycle entries must be objects")
        speeds = voice.get("speed_by_level", {})
        if not isinstance(speeds, Mapping):
            raise ValueError("state voice.speed_by_level must be an object")

        report_config = data.get("report_config")
        signals_state = data.get("signals")
        raw_signal_config = (
            signals_state.get("config")
            if isinstance(signals_state, Mapping)
            else None
        )
        # Restore the classifier config from the snapshot instead of reading
        # the environment, so a load is independent of the caller's CC_* vars.
        signal_config = (
            SignalConfig(
                consecutive_fluent_for_upgrade=int(
                    raw_signal_config["consecutive_fluent_for_upgrade"]
                ),
                consecutive_silences_for_stuck=int(
                    raw_signal_config["consecutive_silences_for_stuck"]
                ),
                long_silence_seconds=float(
                    raw_signal_config["long_silence_seconds"]
                ),
                low_confidence_threshold=float(
                    raw_signal_config["low_confidence_threshold"]
                ),
                help_phrases=tuple(
                    str(phrase) for phrase in raw_signal_config["help_phrases"]
                ),
            )
            if isinstance(raw_signal_config, Mapping)
            else None
        )
        profile = cls(
            age=int(data["age"]),
            initial_level_override=int(data["initial_level"]),
            signal_config=signal_config,
            voice_config=VoiceConfig(
                voice_id=str(voice["voice_id"]),
                pitch=float(voice["pitch"]),
                speed_by_level={
                    int(level): float(speed)
                    for level, speed in speeds.items()
                },
            ),
            lifecycle_config=SessionLifecycleConfig(
                scaffold_silence_seconds=float(
                    lifecycle["scaffold_silence_seconds"]
                ),
                away_silence_seconds=float(lifecycle["away_silence_seconds"]),
            ),
            clock=clock,
            mode=_cast_mode(data["mode"]),
            session_id=str(data["session_id"]),
            child_id=str(data["child_id"]),
            report_config=(
                ReportConfig.from_dict(report_config)
                if isinstance(report_config, Mapping)
                else ReportConfig()
            ),
        )

        signals = data["signals"]
        ladder = data["ladder"]
        topics = data["topics"]
        pending = data.get("pending", {})
        if not all(
            isinstance(item, Mapping)
            for item in (signals, ladder, topics, pending)
        ):
            raise ValueError("state signal/ladder/topic entries must be objects")

        profile._initial_level = int(data["initial_level"])
        profile._signals.load_state(signals)
        profile._ladder.load_state(ladder)
        profile._topics.load_state(topics)
        profile._pending = Intervention(
            step=LadderStep(int(pending.get("step", 0))),
            mode=_cast_mode(pending.get("mode", "immersion")),
            prompt_hint=str(pending.get("prompt_hint", "")),
            reset_topic=bool(pending.get("reset_topic", False)),
        )
        profile._away_reprompted = bool(data.get("away_reprompted", False))

        session = data.get("session", {})
        if isinstance(session, Mapping):
            profile._session_started_at = _optional_float(
                session.get("started_at")
            )
            profile._session_ended_at = _optional_float(
                session.get("ended_at")
            )
            profile._session_ended = bool(session.get("ended", False))

        profile._assistant_texts = [
            str(text) for text in data.get("assistant_texts", [])
        ]
        ai_texts = data.get("ai_text_by_seq", {})
        if isinstance(ai_texts, Mapping):
            profile._ai_text_by_seq = {
                int(seq): str(text) for seq, text in ai_texts.items()
            }
        turn_meta = data.get("turn_meta", {})
        if isinstance(turn_meta, Mapping):
            profile._turn_meta = {
                int(seq): dict(meta)
                for seq, meta in turn_meta.items()
                if isinstance(meta, Mapping)
            }
        profile._latency_samples = [
            float(value) for value in data.get("latency_samples", [])
        ]
        parent = data.get("parent", {})
        if isinstance(parent, Mapping):
            decision = parent.get("decision")
            profile._parent_decision = (
                None if decision is None else str(decision)
            )
            profile._parent_applied_at = _optional_float(
                parent.get("applied_at")
            )
        return profile

    def reprompt(self) -> TurnInstruction:
        """Throw a fresh cold-start topic/activity into the conversation.

        Tickets 09 (ladder step 3) and 10 (long-silence re-engagement) call
        this instead of reaching into the topic submodule. It rotates the
        activity pool so the same activity is never thrown twice in a row, and
        it leaves the level layer untouched.
        """
        self._topics.reprompt()
        return self._instruction(NO_INTERVENTION)

    def on_session_end(self) -> None:
        """Record the end time; safe to call more than once.

        The gateway may observe ending from the session ``close`` event and
        again from the job-shutdown callback, so the first call wins and later
        calls are no-ops.
        """
        if self._session_ended:
            return
        self._session_ended = True
        self._session_ended_at = self._clock()
        logger.info(
            "session end: level=%d turns=%d",
            self.level,
            len(self._signals.turns),
        )

    def get_constraint_card(self, level: int) -> ConstraintCard:
        """Return the static card for level 1-5, like StubProfile does."""
        return self._book.card(level)

    def _greeting_text(self, topic: str) -> str:
        return _render(_GREETING_TEMPLATES[self.level], topic)

    def _scaffold_text(self) -> str:
        return _SCAFFOLD_TEXTS[self.level]

    def _reprompt_text(self) -> str:
        return _render(_REPROMPT_TEMPLATES[self.level], self._topics.topic)

    def _goodbye_text(self) -> str:
        return _GOODBYE_TEXTS[self.level]

    def _record_signal(self, signal: TurnSignal) -> None:
        """Feed one classified signal to the ladder for the next instruction.

        A PENDING signal is transparent: it neither advances the ladder nor
        replaces an already-pending intervention. A level-3 intervention also
        rotates the topic through ``TopicEngine.reprompt``; the level layer is
        never touched.
        """
        if signal is TurnSignal.PENDING:
            return
        intervention = self._ladder.on_signal(signal)
        if intervention.reset_topic:
            self._topics.reprompt()
        if intervention.step is not LadderStep.NONE:
            logger.info(
                "scaffold step %d: signal=%s mode=%s topic=%r",
                int(intervention.step),
                signal,
                intervention.mode,
                self._topics.topic,
            )
        self._pending = intervention

    def _instruction(
        self, intervention: Intervention = NO_INTERVENTION
    ) -> TurnInstruction:
        level = self.level
        card = self._book.card(level)
        prompt = self._book.render_prompt(level)
        if intervention.prompt_hint:
            prompt = f"{prompt}\n{intervention.prompt_hint}"
        mode = self._mode
        if intervention.step is not LadderStep.NONE:
            mode = intervention.mode
        return TurnInstruction(
            system_prompt=prompt,
            voice=self._voice_config.voice_for_level(level, card.speed),
            level=level,
            mode=mode,
            topic_hint=self._topics.topic,
        )


def _topic_key(topic: str) -> str:
    """Return one short activity word for tight sentence budgets."""
    match = _WORD_RE.search(topic)
    return match.group(0).casefold() if match else topic.strip()


def _cast_mode(value: object) -> Mode:
    if value not in ("immersion", "scaffolding"):
        raise ValueError(f"mode must be 'immersion' or 'scaffolding', got {value!r}")
    return value


def _mode(value: object, fallback: Mode) -> Mode:
    return value if value in ("immersion", "scaffolding") else fallback


def _level(value: object, fallback: int) -> int:
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_LEVEL <= value <= MAX_LEVEL
    ):
        return value
    return fallback


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError("state timestamp must be a number")
    return float(value)


def _render(template: str, topic: str) -> str:
    key = _topic_key(topic)
    return template.format(
        key=key,
        Key=key[:1].upper() + key[1:],
        topic=topic.strip(),
    )
