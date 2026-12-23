"""Orchestrator for the child-English profile.

This class is the only place that ties the submodules together: it resolves the
initial level from age or an override, asks ``constraint_cards`` for the card
and prompt, asks ``voice_config`` for the turn's voice, delegates turn signal
classification (and the Parent Panel's manual level moves) to
``signal_classifier``, and delegates topic following plus cold-start activities
to ``topic_engine``. The single-responsibility submodules never import each
other's internals.

Topics and difficulty stay orthogonal: only ``topic_engine`` decides the hint,
and only ``constraint_cards`` / ``voice_config`` decide the level layer. Ticket
09 extends this same unchanged ``AgentProfile`` seam with the scaffolding
ladder, reusing :meth:`ChildEnglishProfile.reprompt`. Ticket 10 adds the
session lifecycle: a proactive opening greeting, a thinking-pause scaffold, and
a long-silence re-prompt followed by a gentle goodbye, all through the optional
``TurnInstruction`` returned by ``on_silence``. Observed gaps arrive through
``observe_silence`` and never trigger proactive speech.

Reporting and snapshot serialization live in ``report.py`` /
``session_state.py``; this class only orchestrates them.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from ..._util import WORD_RE, env_int
from ..base import (
    MAX_LEVEL,
    MIN_LEVEL,
    ChildMemo,
    ChildProfileInfo,
    ConstraintCard,
    GuardMode,
    Mode,
    SessionLifecycleConfig,
    TurnInstruction,
    Utterance,
    validate_level,
)
from .constraint_cards import ConstraintBook, load_constraint_book
from .memo import extract_session_memo, format_memo_hint
from .report import (
    ReportInput,
    ReportTurn,
    build_parent_report,
)
from .scaffolding import (
    Intervention,
    LadderStep,
    NO_INTERVENTION,
    ScaffoldingLadder,
)
from .session_state import (
    dump_snapshot,
    load_snapshot,
    mode_or_fallback,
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
from .voice_config import VoiceConfig, resolve_voice_id

logger = logging.getLogger(__name__)

DEFAULT_AGE = 5
DEFAULT_CHILD_ID = "default-child"
AGE_ENV = "CC_CHILD_AGE"
LEVEL_OVERRIDE_ENV = "CC_INITIAL_LEVEL_OVERRIDE"

# Fixed, deterministic texts. Every line stays inside the level's
# ``max_sentence_length`` (including the topic words) so proactive speech obeys
# the same simple-English budget as an LLM reply. ``{key}`` is one activity word
# and ``{topic}`` is the full cold-start topic.
_GREETING_TEMPLATES: dict[int, str] = {
    # Warm hello first. The Seed Theme is offered only later and only when the
    # child has no topic of their own.
    1: "Hi! How are you?",
    2: "Hi! I'm CC. How are you?",
    3: "Hi! I'm CC Mama. How is your day?",
    4: "Hello! It's so good to chat with you today. How are you feeling?",
    5: "Hi there! It's so good to chat with you today. How is your day going?",
}
#: Named greetings, used when the session context supplies the child's name.
#: Each stays inside the level's ``max_sentence_length`` word budget (the
#: child's name is the one addition a warm hello is allowed to make).
_NAMED_GREETING_TEMPLATES: dict[int, str] = {
    1: "Hi, {name}!",
    2: "Hi {name}! How are you?",
    3: "Hi {name}! I'm CC Mama. How is your day?",
    4: "Hello, {name}! It's so good to chat with you today. How are you feeling?",
    5: "Hi {name}! It's so good to chat with you today. How is your day going?",
}

#: Appended to the conversation prompt: the child leads, Level is a ceiling.
_CONVERSATION_GUIDE = (
    "Follow the child's lead. React to what the child just said before asking "
    "anything new. If the child changes the subject, go with it. Never repeat "
    "a question you already asked. If the child says they don't know, offer a "
    "simple choice or one example instead of asking again. Only if a word is "
    "clearly garbled or truly does not fit the conversation, confirm it before "
    "switching topics: say the English word, then ask one very short Chinese "
    "question, and wait. For example: \"Dinosaur? 你说的是恐龙吗？\" Do not "
    "confirm clear, common words or clear short answers (dinosaur, T-Rex, "
    "yeah, bye); continue naturally instead. Never answer your own "
    "confirmation. Use Chinese only for this confirmation, never for ordinary "
    "replies."
)

#: Short greetings/fillers that should always get a warm, natural reply rather
#: than a drilled sentence, even after conversation has started.
_SMALL_TALK_WORDS = frozenset(
    "hi hello hey good morning afternoon evening how are you i m am fine okay "
    "ok great nice to meet thanks thank bye see later today what s up doing it "
    "going teacher cc mama day feeling".split()
)
_GREETING_WORDS = frozenset(
    {"hi", "hello", "hey", "morning", "afternoon", "evening"}
)
_CHINESE_GREETINGS = ("你好", "嗨", "\u8001\u5e08\u597d", "早上好", "晚上好")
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
    5: "Let's try something new. Tell me about {topic}.",
}
#: Re-engagement keeps the child's own topic when one exists.
_CHILD_TOPIC_REPROMPT_TEMPLATES: dict[int, str] = {
    1: "Let's keep going! {Key}?",
    2: "Let's talk more! {Key}?",
    3: "Let's keep talking about {topic}. Tell me more!",
    4: "Let's stay with {topic}. What else do you like?",
    5: "Let's keep talking about {topic}. What else can you tell me?",
}
_GOODBYE_TEXTS: dict[int, str] = {
    1: "Bye bye! Good job!",
    2: "Bye bye! You did great.",
    3: "Bye bye! You did a great job.",
    4: "Bye bye! You did a great job today.",
    5: "Goodbye! You did a great job today. See you soon.",
}
#: Spoken heads-up shortly before the Session Cap: a wrap-up cue, not the
#: goodbye (the Cap still ends with ``_GOODBYE_TEXTS``). Each line stays inside
#: the level's ``max_sentence_length`` word budget.
_CAP_WARNING_TEXTS: dict[int, str] = {
    1: "Almost time to go.",
    2: "Almost time to go. One more?",
    3: "We have a little time left. Let's play one more.",
    4: "We are almost out of time today. Let's finish this one, then say goodbye.",
    5: "We are almost out of time today. Let's finish our last idea, then say goodbye.",
}

#: One-shot guidance appended to the instruction *after* a partial success.
#: The child showed understanding in Chinese; the reply should acknowledge it
#: and gently invite the same thing in English at the current level. It is not
#: a scaffolding intervention and never changes level or stuck count.
_PARTIAL_SUCCESS_HINTS: dict[int, str] = {
    1: (
        "The child understood but answered in Chinese. Acknowledge it warmly, "
        "then gently invite one English word."
    ),
    2: (
        "The child understood but answered in Chinese. Acknowledge it warmly, "
        "then gently invite a short English phrase."
    ),
    3: (
        "The child understood but answered in Chinese. Acknowledge it warmly, "
        "then gently invite a short English sentence."
    ),
    4: (
        "The child understood but answered in Chinese. Acknowledge it warmly, "
        "then gently invite a complete English sentence with one detail."
    ),
    5: (
        "The child understood but answered in Chinese. Acknowledge it warmly, "
        "then gently invite two or three English sentences."
    ),
}


def _resolve_age(age: int | None, child_age: int | None = None) -> int:
    if age is not None:
        return age
    if child_age is not None:
        return child_age
    value = env_int(AGE_ENV)
    return DEFAULT_AGE if value is None else value


def _resolve_override(initial_level_override: int | None) -> int | None:
    value = (
        env_int(LEVEL_OVERRIDE_ENV)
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
        voice_config: VoiceConfig | None = None,
        signal_config: SignalConfig | None = None,
        lifecycle_config: SessionLifecycleConfig | None = None,
        clock: Callable[[], float] | None = None,
        mode: Mode = "immersion",
        topic_hint: str = "",
        session_id: str | None = None,
        child_id: str | None = None,
        child_profile: ChildProfileInfo | None = None,
    ) -> None:
        self._book = constraint_book or load_constraint_book()
        self._child_name = child_profile.name.strip() if child_profile else ""
        self._interests = child_profile.interests if child_profile else ()
        self._memo = child_profile.memo if child_profile else ChildMemo()
        child_age = child_profile.age if child_profile else None
        self._age = _resolve_age(age, child_age)
        # Validate age even when an override pins the level: a bad age in the
        # environment should fail loudly, not sit dormant until the override
        # is removed. A bad age that arrived from the session context is
        # dropped instead: a bad field must never stop a session from starting.
        try:
            age_level = self._book.level_for_age(self._age)
        except ValueError:
            if age is None and child_age is not None:
                logger.warning(
                    "unsupported child age %r from session context; "
                    "using the default age",
                    child_age,
                )
                self._age = _resolve_age(None)
                age_level = self._book.level_for_age(self._age)
            else:
                raise
        override = _resolve_override(initial_level_override)
        initial_level = override if override is not None else age_level
        self._initial_level = initial_level
        self._signals = SignalClassifier(
            config=signal_config, initial_level=initial_level
        )
        # An injected config still wins. Otherwise the parent-selected voice
        # from the session context chooses the identity; empty/unknown values
        # fall back to ``TTS_VOICE`` / the default.
        selected_voice = (
            child_profile.voice_id if child_profile is not None else ""
        )
        self._voice_config = voice_config or VoiceConfig(
            voice_id=resolve_voice_id(selected_voice)
        )
        self._lifecycle = lifecycle_config or SessionLifecycleConfig.from_env()
        self._clock = clock or time.time
        self._mode = mode
        self._topics = TopicEngine(pool=activity_pool, initial_topic=topic_hint)
        self._ladder = ScaffoldingLadder()
        self._pending: Intervention = NO_INTERVENTION
        # Set while a partial-success turn awaits its next instruction; the
        # hint is included exactly once and then cleared.
        self._partial_success_pending = False
        # True only for the reply to the child's most recent turn when that
        # turn was just a greeting/filler. Cleared by ``on_turn_end`` so later
        # silence checkpoints cannot inherit warm-up mode.
        self._small_talk_pending = False
        self._session_started_at: float | None = None
        self._session_ended_at: float | None = None
        self._session_ended = False
        self._session_id = session_id or uuid.uuid4().hex
        if child_id is not None:
            self._child_id = child_id
        elif child_profile is not None and child_profile.profile_id:
            self._child_id = child_profile.profile_id
        else:
            self._child_id = DEFAULT_CHILD_ID
        # Report-only state. Assistant replies arrive as a notification and are
        # paired with the child turn they answered; latency samples are fed by
        # the gateway from its existing TTFT collector.
        self._assistant_texts: list[str] = []
        self._ai_text_by_seq: dict[int, str] = {}
        # Non-None only between on_turn_end and the first assistant reply; this
        # is what makes the pairing "first reply after the turn" rather than
        # "every assistant message since the turn".
        self._awaiting_ai_text_for_seq: int | None = None
        self._turn_meta: dict[int, dict[str, object]] = {}
        self._latency_samples: list[float] = []
        # Barge-in naturalness (ADR-0008): False Interruption count, real
        # barge-in count and measured response times.
        self._false_interruption_count = 0
        self._barge_in_count = 0
        self._barge_in_response_samples: list[float] = []
        # Set after the first away-threshold silence has re-prompted the child.
        # Any finalized child utterance clears it, so a re-engaged child can
        # never be sent the goodbye that follows an unanswered re-prompt.
        self._away_reprompted = False

    # The following 1:1 forwarding properties are the documented state API the
    # report and tests read; they are intentionally not wrapped in newtypes.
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
    def child_name(self) -> str:
        """The child's name from the session context ("" in local mode)."""
        return self._child_name

    @property
    def interests(self) -> tuple[str, ...]:
        """Interest tags from the session context (stored for later use)."""
        return self._interests

    @property
    def initial_level(self) -> int:
        """The level the session started at, before upgrades or downgrades."""
        return self._initial_level

    @property
    def latency_samples(self) -> tuple[float, ...]:
        """Reported first-response latencies in milliseconds."""
        return tuple(self._latency_samples)

    @property
    def assistant_texts(self) -> tuple[str, ...]:
        """Every finalized assistant message, for debugging and tests."""
        return tuple(self._assistant_texts)

    @property
    def false_interruption_count(self) -> int:
        """How many resumed False Interruptions the gateway reported."""
        return self._false_interruption_count

    @property
    def barge_in_count(self) -> int:
        """How many committed barge-ins the gateway reported."""
        return self._barge_in_count

    @property
    def barge_in_response_samples(self) -> tuple[float, ...]:
        """Measured barge-in response times in milliseconds."""
        return tuple(self._barge_in_response_samples)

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
        """Follow the child's topic, then classify the turn."""
        # The child is back: an unanswered re-prompt is no longer "unanswered",
        # so the next away silence starts the re-prompt cycle from the top.
        self._away_reprompted = False
        self._small_talk_pending = _is_small_talk(utterance.transcript)
        # A new child turn closes the previous reply window: a late proactive
        # message must not be paired with the turn that just started.
        self._awaiting_ai_text_for_seq = None
        signal = self._signals.on_utterance(utterance)
        # Only a confidently fluent English turn may move the topic. Fillers,
        # stuck turns and low-confidence ASR noise must not hijack the thread.
        if signal is TurnSignal.FLUENT:
            previous_topic = self._topics.child_topic
            self._topics.on_utterance(utterance.transcript)
            if self._topics.child_topic != previous_topic:
                logger.info(
                    "child topic: %r -> %r",
                    previous_topic,
                    self._topics.child_topic,
                )
        # A Chinese answer that shows understanding earns one-shot English
        # elicitation on the next instruction, not a ladder escalation.
        self._partial_success_pending = signal is TurnSignal.PARTIAL_SUCCESS
        # The reply's mode/level are refined by ``on_turn_end`` once the
        # pending ladder intervention is known; this is a safe fallback for a
        # turn that never receives one.
        self._turn_meta[self._signals.turns[-1].seq] = {
            "ai_mode": self._mode,
            "ai_level": self.level,
        }
        self._record_signal(signal)

    def observe_silence(self, duration: float) -> None:
        """Classify an observed gap without touching proactive lifecycle state.

        This is the speech-onset / framework-away path. It records the actual
        silence total and feeds the stuck/ladder signals, but it never
        re-prompts, rotates the topic or ends the session.
        """
        signal = self._signals.observe_silence(duration)
        logger.debug("observed silence %.1fs -> %s", duration, signal)
        # Record the intended ladder signal but never rotate the topic here:
        # observation is classification-only. The reset is applied when the
        # next turn instruction is actually produced.
        self._record_signal(signal, apply_topic_reset=False)

    def on_silence(self, duration: float) -> TurnInstruction | None:
        """Return proactive speech for a gateway timer checkpoint.

        This is only called by the gateway's 2.5s/90s timers. A thinking pause
        returns a gentle scaffold prompt without touching the level. An
        away-threshold silence returns one re-prompt (Silence Auto-End); a
        second unanswered away checkpoint (after the grace window) returns a
        goodbye with ``end_session=True``. Actual silence
        totals are recorded by :meth:`observe_silence`, never here. Any
        finalized child utterance resets the away/re-prompt state.
        """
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
        """Observe a barge-in that the gateway confirmed with a committed turn.

        This is informational for the demo log and the parent report (a VAD
        onset or a resumed false interruption never reaches the profile). It
        never changes the level or the scaffolding ladder.
        """
        self._barge_in_count += 1
        logger.info("barge-in observed: count=%d", self._barge_in_count)

    def on_false_interruption(self) -> None:
        """Record a resumed False Interruption from the gateway (ADR-0008)."""
        self._false_interruption_count += 1
        logger.info(
            "false interruption observed: count=%d",
            self._false_interruption_count,
        )

    def record_barge_in_response(self, latency_ms: float) -> None:
        """Record one measured barge-in response time, in milliseconds."""
        self._barge_in_response_samples.append(_validated_latency_ms(latency_ms))

    def on_turn_end(self) -> TurnInstruction:
        # An observed-silence ladder reset is deferred until the next real
        # instruction, so observation itself never rotates the topic.
        if self._pending.reset_topic:
            self._topics.reset_to_seed()
        instruction = self._instruction(
            self._pending,
            include_partial_success_hint=self._partial_success_pending,
            rapport=self._small_talk_pending,
        )
        self._partial_success_pending = False
        self._small_talk_pending = False
        if self._signals.turns:
            # Record the reply's actual mode and level: the ladder intervention
            # decides the former and the instruction's level is the current one.
            seq = self._signals.turns[-1].seq
            self._turn_meta[seq] = {
                "ai_mode": instruction.mode,
                "ai_level": instruction.level,
            }
            # Only the first assistant reply after this turn is paired.
            self._awaiting_ai_text_for_seq = seq
        self._pending = NO_INTERVENTION
        return instruction

    def on_assistant_utterance(self, text: str) -> None:
        """Pair the first assistant reply after ``on_turn_end`` with that turn.

        Proactive assistant messages (greeting/scaffold/re-prompt/goodbye) and
        any extra assistant messages are never appended to a child turn.
        """
        cleaned = text.strip()
        if not cleaned:
            return
        self._assistant_texts.append(cleaned)
        seq = self._awaiting_ai_text_for_seq
        if seq is None:
            return
        self._awaiting_ai_text_for_seq = None
        if seq not in self._ai_text_by_seq:
            self._ai_text_by_seq[seq] = cleaned

    def record_response_latency(self, latency_ms: float) -> None:
        """Record one measured first-response latency sample, in milliseconds."""
        self._latency_samples.append(_validated_latency_ms(latency_ms))

    def on_parent_level_adjust(self, delta: int) -> TurnInstruction:
        """Move the level by ``delta`` rungs for the Parent Panel (ADR-0004).

        Returns the next instruction at the (possibly unchanged) level so the
        gateway can apply the new prompt and voice immediately.
        """
        event = self._signals.adjust_level(delta, at=self._clock())
        if event is not None:
            logger.info(
                "level parent_adjust: %d -> %d", event.from_level, event.to_level
            )
        return self._instruction()

    def on_parent_exit(self) -> TurnInstruction:
        """The parent ended the session: say goodbye and end (ADR-0005)."""
        logger.info("parent exit -> goodbye")
        return self._goodbye_instruction()

    def build_session_memo(self) -> dict[str, list[str]]:
        """Rule-extracted Session Memo for the next session (specs/0007).

        Only FLUENT child turns contribute words, and only the last Child Topic
        (never the Seed Theme) is remembered. No model call, no raw sentences.
        """
        fluent_texts = [
            turn.transcript
            for turn in self._signals.turns
            if turn.signal is TurnSignal.FLUENT
        ]
        return extract_session_memo(
            child_topic=self._topics.child_topic,
            fluent_transcripts=fluent_texts,
        )

    def build_parent_report(self) -> dict[str, object]:
        """Build the single JSON parent-report snapshot for this session.

        Finalizes the session end time (idempotently) first, so a caller never
        has to remember the ordering. The report contains text and metrics
        only; no audio is ever collected.
        """
        self.on_session_end()
        report_turns = []
        for turn in self._signals.turns:
            meta = self._turn_meta.get(turn.seq, {})
            report_turns.append(
                ReportTurn(
                    turn=turn,
                    ai_text=self._ai_text_by_seq.get(turn.seq, ""),
                    ai_mode=mode_or_fallback(meta.get("ai_mode"), self._mode),
                    ai_level=_level(meta.get("ai_level"), self.level),
                )
            )

        return build_parent_report(
            ReportInput(
                session_id=self._session_id,
                child_id=self._child_id,
                started_at=self._session_started_at,
                ended_at=self._session_ended_at,
                initial_level=self._initial_level,
                final_level=self.level,
                turns=report_turns,
                silences=self._signals.silences,
                level_changes=self._signals.level_changes,
                stuck_count=self._signals.stuck_count,
                scaffold_count=self._ladder.scaffold_count,
                latency_samples=self._latency_samples,
                vocab_pool=self._book.card(self.level).vocabulary,
                false_interruption_count=self._false_interruption_count,
                barge_in_count=self._barge_in_count,
                barge_in_response_samples=self._barge_in_response_samples,
            )
        )

    def dump_state(self) -> dict[str, object]:
        """Serialize the whole session into a JSON-serializable snapshot."""
        return dump_snapshot(
            session_id=self._session_id,
            child_id=self._child_id,
            age=self._age,
            initial_level=self._initial_level,
            mode=self._mode,
            voice=self._voice_config,
            lifecycle=self._lifecycle,
            signals=self._signals.dump_state(),
            ladder=self._ladder.dump_state(),
            topics=self._topics.dump_state(),
            pending=self._pending,
            away_reprompted=self._away_reprompted,
            started_at=self._session_started_at,
            ended_at=self._session_ended_at,
            ended=self._session_ended,
            assistant_texts=self._assistant_texts,
            ai_text_by_seq=self._ai_text_by_seq,
            turn_meta=self._turn_meta,
            latency_samples=self._latency_samples,
            false_interruption_count=self._false_interruption_count,
            barge_in_count=self._barge_in_count,
            barge_in_response_samples=self._barge_in_response_samples,
        )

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
        snapshot = load_snapshot(data)
        profile = cls(
            age=snapshot.age,
            initial_level_override=snapshot.initial_level,
            # The snapshot restores its own config below; passing a default
            # avoids reading the caller's ``CC_*`` environment.
            signal_config=SignalConfig(),
            voice_config=snapshot.voice,
            lifecycle_config=snapshot.lifecycle,
            clock=clock,
            mode=snapshot.mode,
            session_id=snapshot.session_id,
            child_id=snapshot.child_id,
        )

        profile._initial_level = snapshot.initial_level
        profile._signals.load_state(snapshot.signals)
        profile._ladder.load_state(snapshot.ladder)
        profile._topics.load_state(snapshot.topics)
        profile._pending = snapshot.pending
        profile._away_reprompted = snapshot.away_reprompted
        profile._session_started_at = snapshot.started_at
        profile._session_ended_at = snapshot.ended_at
        profile._session_ended = snapshot.ended
        profile._assistant_texts = list(snapshot.assistant_texts)
        profile._ai_text_by_seq = dict(snapshot.ai_text_by_seq)
        profile._turn_meta = {
            seq: dict(meta) for seq, meta in snapshot.turn_meta.items()
        }
        profile._latency_samples = list(snapshot.latency_samples)
        profile._false_interruption_count = snapshot.false_interruption_count
        profile._barge_in_count = snapshot.barge_in_count
        profile._barge_in_response_samples = list(
            snapshot.barge_in_response_samples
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

    def on_session_cap_warning(self) -> TurnInstruction | None:
        """Warn the child shortly before the Session Cap (about 30 s left).

        A proactive wrap-up line with ``end_session=False``: the gateway keeps
        the session going and asks ``on_session_cap`` for the goodbye at the
        deadline. Level and prompt are untouched.
        """
        logger.info("session cap warning -> wrap-up")
        return replace(
            self._instruction(),
            proactive_text=_CAP_WARNING_TEXTS[self.level],
            end_session=False,
        )

    def on_session_cap(self) -> TurnInstruction:
        """The session reached its Session Cap: say goodbye and end.

        Returns the same goodbye instruction the away path uses
        (``end_session=True``); the level layer is untouched.
        """
        logger.info("session cap reached -> goodbye")
        return self._goodbye_instruction()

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
        if self._child_name:
            return _NAMED_GREETING_TEMPLATES[self.level].format(
                name=self._child_name
            )
        return _render(_GREETING_TEMPLATES[self.level], topic)

    def _scaffold_text(self) -> str:
        return _SCAFFOLD_TEXTS[self.level]

    def _reprompt_text(self) -> str:
        if self._topics.child_topic:
            return _render(
                _CHILD_TOPIC_REPROMPT_TEMPLATES[self.level],
                self._topics.child_topic,
            )
        return _render(_REPROMPT_TEMPLATES[self.level], self._topics.seed_topic)

    def _goodbye_text(self) -> str:
        return _GOODBYE_TEXTS[self.level]

    def _goodbye_instruction(self) -> TurnInstruction:
        """The shared goodbye shape: proactive text plus end_session."""
        return replace(
            self._instruction(),
            proactive_text=self._goodbye_text(),
            end_session=True,
        )

    def _record_signal(
        self, signal: TurnSignal, *, apply_topic_reset: bool = True
    ) -> None:
        """Feed one classified signal to the ladder for the next instruction.

        A PENDING signal is transparent: it neither advances the ladder nor
        replaces an already-pending intervention. A level-3 intervention resets
        to a fresh Seed Theme (the child is stuck, so scaffolding may override
        the Child Topic); ``observe_silence`` defers that reset to the next real
        instruction. The level layer is never touched.
        """
        if signal is TurnSignal.PENDING:
            return
        intervention = self._ladder.on_signal(signal)
        if intervention.reset_topic:
            if apply_topic_reset:
                self._topics.reset_to_seed()
                # Mark it applied so ``on_turn_end`` does not rotate twice.
                intervention = replace(intervention, reset_topic=False)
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
        self,
        intervention: Intervention = NO_INTERVENTION,
        *,
        include_partial_success_hint: bool = False,
        rapport: bool = False,
    ) -> TurnInstruction:
        level = self.level
        card = self._book.card(level)
        stage = self._conversation_stage(rapport=rapport)
        if stage == "warmup":
            prompt = self._warmup_prompt(level, card.max_sentence_length)
        else:
            prompt = self._conversation_prompt(level, card.max_sentence_length)
        if intervention.prompt_hint:
            prompt = f"{prompt}\n{intervention.prompt_hint}"
        if include_partial_success_hint:
            prompt = f"{prompt}\n{_PARTIAL_SUCCESS_HINTS[level]}"
        mode = self._mode
        if intervention.step is not LadderStep.NONE:
            mode = intervention.mode
        # The live agent never rewrites a reply. Level is a prompt-level
        # ceiling; the gateway only de-duplicates sentences in ``off`` mode.
        # ``soft``/``strict`` remain available for offline experiments.
        guard_mode: GuardMode = "off"
        return TurnInstruction(
            system_prompt=prompt,
            voice=self._voice_config.voice_for_level(level, card.speed),
            level=level,
            mode=mode,
            topic_hint=self._topics.topic,
            guard_mode=guard_mode,
        )

    def _conversation_stage(self, *, rapport: bool) -> str:
        """Warm-up for the first two child turns or a greeting; then conversation."""
        if rapport:
            return "warmup"
        if len(self._signals.turns) <= 2:
            return "warmup"
        return "conversation"

    def _warmup_prompt(self, level: int, max_words: int) -> str:
        """Prompt for hello / small talk: warm, natural, no pattern drilling."""
        lines = [
            "You are CC Mama, a warm, playful English teacher talking "
            "with a young child.",
            f"You are speaking at Level {level}.",
            "This is the warm-up: simply say hello and get to know the child.",
            "If the child says hello or makes small talk, greet them back "
            "warmly and naturally first.",
            "Do not recite lesson sentences, drill grammar, or quiz the child.",
            "Follow the child's lead: if they are telling you something, "
            "stay with it and do not change the subject.",
            "React to what the child actually said, then ask at most one "
            "friendly question about their day, feelings, or what they are doing.",
            "Use very simple English and keep each sentence to at most "
            f"{max_words} words.",
        ]
        self._append_child_name_hint(lines, when="warmly when you greet them")
        self._append_memo_hint(lines)
        return "\n".join(lines)

    def _conversation_prompt(self, level: int, max_words: int) -> str:
        """Child-led conversation with Level as a ceiling, not a target list."""
        spec = self._book.spec(level)
        lines = [
            "You are CC Mama, a warm, playful English teacher talking "
            "with a young child.",
            f"You are speaking at Level {level}.",
            _CONVERSATION_GUIDE,
            "Do not recite lesson sentences or sound like a quiz.",
            "Speak at or below Level "
            f"{level}: use simple words, sentences of at most {max_words} "
            f"words, speaking speed {spec.speed_guidance}.",
            "Ask at most one question in a reply.",
        ]
        self._append_child_name_hint(lines, when="warmly sometimes")
        if not self._topics.has_child_topic and self._topics.seed_topic:
            lines.append(
                "If the child has no topic, gently offer today's theme: "
                f"{self._topics.seed_topic}."
            )
        return "\n".join(lines)

    def _append_memo_hint(self, lines: list[str]) -> None:
        """Add the Session Memo soft hint; warm-up prompt only, never later."""
        hint = format_memo_hint(self._memo)
        if hint:
            lines.append(hint)

    def _append_child_name_hint(self, lines: list[str], *, when: str) -> None:
        """Add the active-child name hint shared by both prompt stages."""
        if self._child_name:
            lines.append(
                f"The child's name is {self._child_name}. "
                f"Use their name {when}."
            )


def _is_small_talk(transcript: str) -> bool:
    """True for a greeting/filler turn that should get a warm reply, not a drill."""
    text = transcript.strip()
    if not text:
        return False
    words = [word.casefold() for word in WORD_RE.findall(text)]
    if words:
        if len(words) > 6:
            return False
        # "Hi, I'm Tom" is still a greeting worth answering warmly.
        if words[0] in _GREETING_WORDS:
            return True
        if words[:2] in (
            ["good", "morning"],
            ["good", "afternoon"],
            ["good", "evening"],
        ):
            return True
        return all(word in _SMALL_TALK_WORDS for word in words)
    return any(greeting in text for greeting in _CHINESE_GREETINGS)


def _validated_latency_ms(latency_ms: float) -> float:
    """Validate one non-negative, finite millisecond sample."""
    if isinstance(latency_ms, bool) or not isinstance(latency_ms, (int, float)):
        raise TypeError("latency_ms must be a number")
    if not math.isfinite(latency_ms) or latency_ms < 0:
        raise ValueError("latency_ms must be finite and not negative")
    return float(latency_ms)


def _topic_key(topic: str) -> str:
    """Return one short activity word for tight sentence budgets."""
    match = WORD_RE.search(topic)
    return match.group(0).casefold() if match else topic.strip()


def _level(value: object, fallback: int) -> int:
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_LEVEL <= value <= MAX_LEVEL
    ):
        return value
    return fallback


def _render(template: str, topic: str) -> str:
    key = _topic_key(topic)
    return template.format(
        key=key,
        Key=key[:1].upper() + key[1:],
        topic=topic.strip(),
    )
