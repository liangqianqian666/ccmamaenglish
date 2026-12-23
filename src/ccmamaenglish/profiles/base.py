"""The AgentProfile seam: events in, per-turn instruction out.

The interface is deliberately synchronous and pure. The gateway owns asyncio
and all I/O; profiles only consume events and return data. That keeps the seam
deterministic and lets the fake event source test harness run without audio or
network access.

Silence reaches the profile through two deliberately separate events:

* ``observe_silence`` is classification-only. The gateway feeds it the gaps it
  observes (speech-onset gaps and framework away transitions); the profile
  updates its signals and totals but must never speak, re-prompt, rotate the
  topic or end the session.
* ``on_silence`` is the timer-driven proactive event. The gateway always acts
  on its return: a returned instruction means proactive speech without waiting
  for a child turn (a scaffold prompt, a re-prompt, or a goodbye).

Lifecycle events that produce a new instruction (``on_session_start`` and
``on_turn_end``) also return a :class:`TurnInstruction`. The remaining events
are notifications and return ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol, runtime_checkable

from .._util import env_positive_float, require_positive_number

Mode = Literal["immersion", "scaffolding"]

#: How strictly the gateway must enforce the level's constraint card.
#: ``off`` speaks the LLM reply as written (still sentence-deduplicated).
#: ``soft`` does the same but records validity for observability.
#: ``strict`` is the legacy rewrite/fallback path; the child profile now uses
#: prompts to shape the level so a warm reply is never replaced by a canned
#: pattern sentence.
GuardMode = Literal["off", "soft", "strict"]


class EventName(str, Enum):
    """The six gateway -> profile event names.

    A ``str`` mixin keeps the enum usable anywhere a string is expected (log
    output, dictionaries, comparisons) while giving the seam one shared,
    typo-proof vocabulary. ``__str__`` keeps log lines readable on Python 3.10,
    where ``str(EventName.UTTERANCE)`` would otherwise render as
    ``EventName.UTTERANCE``.
    """

    SESSION_START = "session_start"
    UTTERANCE = "utterance"
    SILENCE = "silence"
    BARGE_IN = "barge_in"
    TURN_END = "turn_end"
    SESSION_END = "session_end"

    def __str__(self) -> str:
        return self.value


MIN_LEVEL = 1
MAX_LEVEL = 5


def validate_level(level: int) -> None:
    """Validate a level is an integer in the supported 1-5 range.

    ``bool`` is rejected explicitly because it is an ``int`` subclass in Python.
    Profiles use this so every implementation shares one definition of a valid
    level.
    """
    if isinstance(level, bool) or not isinstance(level, int):
        raise TypeError(f"level must be an int, got {type(level).__name__}")
    if not MIN_LEVEL <= level <= MAX_LEVEL:
        raise ValueError(
            f"level must be between {MIN_LEVEL} and {MAX_LEVEL}, got {level}"
        )


#: Session Memo limits shared by the cloud contract, gateway parsing and the
#: profile extraction (see specs/0007-session-memo.md).
MEMO_MAX_TOPICS = 1
MEMO_MAX_WORDS = 5
MEMO_MAX_ITEM_CHARS = 32


@dataclass(frozen=True)
class ChildMemo:
    """Session Memo: a tiny, rule-extracted hint from the previous session.

    ``topics`` is the last Child Topic (never a Seed Theme) and ``words`` are a
    few English words the child said. It carries no child sentences, AI replies
    or audio, and is only a soft hint for the warm-up prompt.
    """

    topics: tuple[str, ...] = ()
    words: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not self.topics and not self.words

    def as_wire(self) -> dict[str, list[str]]:
        """The cross-repo JSON shape (``child.memo`` / ``session_memo``)."""
        return {"topics": list(self.topics), "words": list(self.words)}


@dataclass(frozen=True)
class ChildProfileInfo:
    """Child identity carried by the session context.

    Empty for local mode (no session metadata): the profile then falls back to
    its environment-variable defaults, exactly as before.
    """

    profile_id: str = ""
    name: str = ""
    age: int | None = None
    interests: tuple[str, ...] = ()
    #: Parent-selected voice id (empty = no choice; profile uses its default).
    voice_id: str = ""
    #: Session Memo from the previous session (empty = none / not remembered).
    memo: ChildMemo = ChildMemo()


@dataclass(frozen=True)
class Utterance:
    """One finalized child utterance, as observed by the gateway.

    ``confidence`` mirrors the ASR plugin's ``transcript_confidence`` and is
    ``None`` when the provider does not report one, including providers that
    emit a non-positive placeholder such as ``0.0``. ``start`` and ``end`` are
    wall-clock seconds (``time.time()``).
    """

    transcript: str
    confidence: float | None
    start: float
    end: float


@dataclass(frozen=True)
class Voice:
    """Voice selection applied to the text-to-speech engine."""

    voice_id: str
    speed: float = 1.0
    pitch: float = 1.0


@dataclass(frozen=True)
class TurnInstruction:
    """Everything the gateway needs to act on one turn.

    The gateway applies ``system_prompt`` to the LiveKit agent and routes
    synthesis through the TTS engine selected by ``voice``. ``proactive_text``
    is fixed text to say immediately, without waiting for a child turn; it is
    empty for ordinary turns. ``end_session`` means the proactive text is a
    goodbye and the gateway should close the session after saying it.
    ``guard_mode`` tells the gateway how to treat the reply: ``off`` speaks it
    as written, ``soft`` also records validity without rewriting, and
    ``strict`` keeps the legacy rewrite/fallback path.

    The optional fields default to the previous no-op behavior, so every
    existing construction and equality check keeps working unchanged.
    """

    system_prompt: str
    voice: Voice
    level: int
    mode: Mode
    topic_hint: str = ""
    proactive_text: str = ""
    end_session: bool = False
    guard_mode: GuardMode = "strict"


DEFAULT_SCAFFOLD_SILENCE_SECONDS = 2.5
DEFAULT_AWAY_SILENCE_SECONDS = 90.0
DEFAULT_AWAY_GRACE_SECONDS = 30.0

SCAFFOLD_SILENCE_SECONDS_ENV = "CC_SCAFFOLD_SILENCE_SECONDS"
AWAY_SILENCE_SECONDS_ENV = "CC_AWAY_SILENCE_SECONDS"
AWAY_GRACE_SECONDS_ENV = "CC_AWAY_GRACE_SECONDS"


@dataclass(frozen=True)
class SessionLifecycleConfig:
    """Thresholds shared by the profile and the gateway's silence scheduler.

    A thinking pause at ``scaffold_silence_seconds`` gets a gentle scaffold
    prompt; ``away_silence_seconds`` marks a child who probably walked away
    (Silence Auto-End asks once); ``away_grace_seconds`` is how long the
    gateway waits after that question before saying goodbye and ending.
    The gateway starts timers at these thresholds, so the config lives on
    the seam instead of inside a concrete profile.
    """

    scaffold_silence_seconds: float = DEFAULT_SCAFFOLD_SILENCE_SECONDS
    away_silence_seconds: float = DEFAULT_AWAY_SILENCE_SECONDS
    away_grace_seconds: float = DEFAULT_AWAY_GRACE_SECONDS

    def __post_init__(self) -> None:
        require_positive_number(
            self.scaffold_silence_seconds, "scaffold_silence_seconds"
        )
        require_positive_number(
            self.away_silence_seconds, "away_silence_seconds"
        )
        require_positive_number(self.away_grace_seconds, "away_grace_seconds")
        # A thinking pause can never be classified as "away"; keeping the
        # thresholds ordered makes the lifecycle state machine unambiguous.
        if self.away_silence_seconds <= self.scaffold_silence_seconds:
            raise ValueError(
                "away_silence_seconds must be greater than "
                "scaffold_silence_seconds"
            )

    @classmethod
    def from_env(cls) -> SessionLifecycleConfig:
        """Build a config from defaults plus the ``CC_*`` environment overrides."""
        return cls(
            scaffold_silence_seconds=env_positive_float(
                SCAFFOLD_SILENCE_SECONDS_ENV, DEFAULT_SCAFFOLD_SILENCE_SECONDS
            ),
            away_silence_seconds=env_positive_float(
                AWAY_SILENCE_SECONDS_ENV, DEFAULT_AWAY_SILENCE_SECONDS
            ),
            away_grace_seconds=env_positive_float(
                AWAY_GRACE_SECONDS_ENV, DEFAULT_AWAY_GRACE_SECONDS
            ),
        )


@dataclass(frozen=True)
class ConstraintCard:
    """Static i+1 constraints for one level.

    Consumed by the gateway-side validator in a later ticket. The gateway only
    reads cards through :meth:`AgentProfile.get_constraint_card`.
    """

    sentence_patterns: tuple[str, ...]
    vocabulary: tuple[str, ...]
    max_sentence_length: int
    speed: float
    #: Curated, natural sentences the gateway may speak when a rewrite fails.
    #: The gateway validates each line against this card before speaking it, so
    #: a bad edit is filtered out instead of reaching TTS. Cards without usable
    #: lines fall back to the deterministic mechanical template.
    fallback_utterances: tuple[str, ...] = ()


@runtime_checkable
class AgentProfile(Protocol):
    """Dependency-inverted business plugin used by the voice gateway."""

    def on_session_start(self) -> TurnInstruction:
        """A session is starting; return the initial turn instruction."""
        ...

    def on_utterance(self, utterance: Utterance) -> None:
        """A child utterance was finalized."""
        ...

    def observe_silence(self, duration: float) -> None:
        """Observe one silence gap; classification only, never proactive.

        The gateway calls this for speech-onset gaps and framework ``away``
        transitions. Implementations update their signal classifier, observed
        silence totals and pending stuck/ladder signals, but MUST NOT speak,
        re-prompt, rotate the topic or end the session.
        """
        ...

    def on_silence(self, duration: float) -> TurnInstruction | None:
        """The gateway's proactive timer fired at ``duration`` seconds.

        Return a :class:`TurnInstruction` when the profile wants the gateway to
        speak ``proactive_text`` without a child turn (a scaffold prompt, a
        re-prompt, or a goodbye with ``end_session=True``). The gateway always
        acts on a returned instruction. Return ``None`` to do nothing.
        """
        ...

    def on_barge_in(self) -> None:
        """A real barge-in was confirmed by a committed child turn.

        VAD onsets alone are not reported, and an interruption the framework
        resumes as noise (a false interruption) never reaches the profile.
        """
        ...

    def on_turn_end(self) -> TurnInstruction:
        """The child's turn ended; return the instruction for the next reply."""
        ...

    def on_session_end(self) -> None:
        """The session is over; flush or persist any profile state."""
        ...

    def on_assistant_utterance(self, text: str) -> None:
        """The agent's reply text was finalized.

        The profile never sees the LLM transcript directly; the gateway feeds
        this notification from the finalized assistant chat item so the parent
        report can pair a reply with the child turn that prompted it.
        """
        ...

    def record_response_latency(self, latency_ms: float) -> None:
        """Report one measured first-response latency for the parent report."""
        ...

    def get_constraint_card(self, level: int) -> ConstraintCard:
        """Return the static constraint card for level 1-5."""
        ...


# --- Optional profile capabilities -----------------------------------------
# These are deliberately NOT part of AgentProfile: minimal profiles such as
# StubProfile and EchoProfile must keep satisfying ``isinstance(profile,
# AgentProfile)`` without implementing them. The gateway checks each with
# ``isinstance(profile, <Protocol>)`` and falls back to a neutral default.
# Factory-side support for the session's child context is declared by a
# ``child_profile`` keyword parameter; ``load_profile`` probes that parameter
# with ``inspect.signature`` because a callable's keyword parameters cannot be
# checked at runtime without calling it.


@runtime_checkable
class SessionCapAware(Protocol):
    """Optional: a profile that says its own goodbye at the Session Cap."""

    def on_session_cap(self) -> TurnInstruction:
        """Return the goodbye instruction; the gateway ends the session."""
        ...


@runtime_checkable
class SessionCapWarningAware(Protocol):
    """Optional: a profile that warns the child shortly before the Cap.

    The gateway arms a heads-up ``SESSION_CAP_WARNING_SECONDS`` before the
    Session Cap and speaks the returned ``proactive_text`` without ending the
    session; the Cap goodbye still follows at the deadline. Return ``None`` to
    stay silent. Profiles without this hook go straight to the Cap goodbye.
    """

    def on_session_cap_warning(self) -> TurnInstruction | None:
        """Return a wrap-up instruction that never ends the session."""
        ...


@runtime_checkable
class SessionIdentity(Protocol):
    """Optional: exposes the session identifier used in the Usage Record."""

    @property
    def session_id(self) -> str: ...


@runtime_checkable
class ParentReportAware(Protocol):
    """Optional: builds the parent report when the session ends."""

    def build_parent_report(self) -> dict[str, object]: ...


@runtime_checkable
class SessionMemoAware(Protocol):
    """Optional: extracts the Session Memo at session end (specs/0007).

    The gateway attaches the returned ``{"topics": [...], "words": [...]}``
    to the Usage Record as ``session_memo`` only when it is non-empty.
    """

    def build_session_memo(self) -> dict[str, list[str]]: ...


@runtime_checkable
class ParentCommandAware(Protocol):
    """Optional: a profile that accepts live commands from the Parent Panel.

    ADR-0004 / ADR-0005: the parent nudges the level by hand and can end the
    session with a gentle goodbye. Both return the instruction the gateway
    should apply; ``on_parent_exit`` returns a goodbye with
    ``end_session=True``.
    """

    def on_parent_level_adjust(self, delta: int) -> TurnInstruction:
        """Adjust the level by ``delta`` (clamped to L1..L5)."""
        ...

    def on_parent_exit(self) -> TurnInstruction:
        """Return the goodbye instruction; the gateway ends the session."""
        ...


@runtime_checkable
class InteractionQualityAware(Protocol):
    """Optional: a profile that records barge-in naturalness signals.

    ADR-0008: the gateway reports False Interruptions (noise resumed by the
    framework) and the measured barge-in response time so the parent report
    can carry both signals. Minimal profiles do not need to implement this.
    """

    def on_false_interruption(self) -> None:
        """A false interruption was resumed and never became a real turn."""
        ...

    def record_barge_in_response(self, latency_ms: float) -> None:
        """Record one measured barge-in response time, in milliseconds."""
        ...
