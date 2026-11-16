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

import os
import re
import time
from collections.abc import Callable
from dataclasses import replace

from ..base import (
    ConstraintCard,
    Mode,
    TurnInstruction,
    Utterance,
    validate_level,
)
from .constraint_cards import ConstraintBook, load_constraint_book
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
from .session_lifecycle import SessionLifecycleConfig
from .topic_engine import ActivityPool, TopicEngine
from .voice_config import DEFAULT_VOICE_CONFIG, VoiceConfig

DEFAULT_AGE = 5
AGE_ENV = "CC_CHILD_AGE"
LEVEL_OVERRIDE_ENV = "CC_INITIAL_LEVEL_OVERRIDE"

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
    ) -> None:
        self._book = constraint_book or load_constraint_book()
        self._age = _resolve_age(age)
        # Validate age even when an override pins the level: a bad age in the
        # environment should fail loudly, not sit dormant until the override
        # is removed.
        age_level = self._book.level_for_age(self._age)
        override = _resolve_override(initial_level_override)
        initial_level = override if override is not None else age_level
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

    def on_session_start(self) -> TurnInstruction:
        """Start the session with a proactive greeting that seeds an activity."""
        if self._session_started_at is None:
            self._session_started_at = self._clock()
        self._topics.cold_start()
        instruction = self._instruction()
        return replace(
            instruction,
            proactive_text=self._greeting_text(instruction.topic_hint),
        )

    def on_utterance(self, utterance: Utterance) -> None:
        """Follow the child's topic, then classify and auto-upgrade the turn."""
        # The child is back: an unanswered re-prompt is no longer "unanswered",
        # so the next away silence starts the re-prompt cycle from the top.
        self._away_reprompted = False
        self._topics.on_utterance(utterance.transcript)
        signal = self._signals.on_utterance(utterance)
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
                return replace(
                    self._instruction(),
                    proactive_text=self._goodbye_text(),
                    end_session=True,
                )
            self._away_reprompted = True
            return replace(
                self.reprompt(),
                proactive_text=self._reprompt_text(),
            )

        if duration >= self._lifecycle.scaffold_silence_seconds:
            return replace(
                self._instruction(),
                proactive_text=self._scaffold_text(),
            )
        return None

    def on_barge_in(self) -> None:
        """Barge-in policy lands with the scaffolding ladder (ticket 09)."""

    def on_turn_end(self) -> TurnInstruction:
        instruction = self._instruction(self._pending)
        self._pending = NO_INTERVENTION
        return instruction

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


def _render(template: str, topic: str) -> str:
    key = _topic_key(topic)
    return template.format(
        key=key,
        Key=key[:1].upper() + key[1:],
        topic=topic.strip(),
    )
