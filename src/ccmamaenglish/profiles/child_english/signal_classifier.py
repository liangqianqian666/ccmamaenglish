"""Turn signal classification for the child-English profile.

The classifier consumes only what the ``AgentProfile`` seam provides: the
finalized transcript, the ASR confidence (``None`` when the provider did not
report one) and utterance timestamps. It never sees audio.

Rules (``ARCHITECTURE.md`` §2.2):

* English answer, confidence not low -> ``FLUENT``.
* Chinese answer without a help phrase -> ``PARTIAL_SUCCESS`` (the child
  understood but did not produce English).
* Chinese answer containing a help phrase -> ``HELP``.
* Low ASR confidence on an English answer -> ``STUCK``.
* Silence is classified by :class:`SignalClassifier.on_silence`: a single
  silence is ``PENDING``; consecutive long silences become ``STUCK``.
* Long response latency is reported by the gateway as a silence (it owns turn
  timing), so the classifier still consumes no audio.

Chinese fluent and Chinese help are distinguished by Unicode CJK detection
plus a configurable help-phrase list. Help takes priority, including in mixed
Chinese/English speech.

All thresholds live in :class:`SignalConfig`; the defaults are the ticket 06
values. Environment overrides are read only when the profile is not given an
explicit config.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum

from ..base import MAX_LEVEL, MIN_LEVEL, Utterance, validate_level

DEFAULT_FLUENT_UPGRADE_STREAK = 2
DEFAULT_STUCK_SILENCE_STREAK = 2
DEFAULT_LONG_SILENCE_SECONDS = 3.0
DEFAULT_LOW_CONFIDENCE_THRESHOLD = 0.6

FLUENT_UPGRADE_STREAK_ENV = "CC_FLUENT_UPGRADE_STREAK"
STUCK_SILENCE_STREAK_ENV = "CC_STUCK_SILENCE_STREAK"
LONG_SILENCE_SECONDS_ENV = "CC_LONG_SILENCE_SECONDS"
LOW_CONFIDENCE_THRESHOLD_ENV = "CC_LOW_CONFIDENCE_THRESHOLD"

# The documented child help phrases, plus the bare "不知道" variant children
# commonly use. Matching is substring-based after whitespace removal.
DEFAULT_HELP_PHRASES: tuple[str, ...] = (
    "我不知道",
    "不知道",
    "不会",
    "帮我",
    "怎么说",
    "什么意思",
    "不懂",
    "教我",
)

# CJK Unified Ideographs and extensions. Chinese punctuation is deliberately
# excluded: a turn is Chinese when it contains a Chinese word.
_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)


class TurnSignal(str, Enum):
    """The five turn/silence classifications from the ADR."""

    FLUENT = "fluent"
    PARTIAL_SUCCESS = "partial_success"
    HELP = "help"
    PENDING = "pending"
    STUCK = "stuck"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class SignalConfig:
    """Configurable classification and auto-upgrade thresholds.

    Defaults: two fluent turns upgrade one level; two consecutive long
    silences are stuck; a silence is long at/above 3.0s; an English turn is low
    confidence below 0.6.
    """

    consecutive_fluent_for_upgrade: int = DEFAULT_FLUENT_UPGRADE_STREAK
    consecutive_silences_for_stuck: int = DEFAULT_STUCK_SILENCE_STREAK
    long_silence_seconds: float = DEFAULT_LONG_SILENCE_SECONDS
    low_confidence_threshold: float = DEFAULT_LOW_CONFIDENCE_THRESHOLD
    help_phrases: tuple[str, ...] = DEFAULT_HELP_PHRASES

    def __post_init__(self) -> None:
        _require_positive_int(
            self.consecutive_fluent_for_upgrade, "consecutive_fluent_for_upgrade"
        )
        # A single silence must never be STUCK, regardless of configuration.
        if (
            isinstance(self.consecutive_silences_for_stuck, bool)
            or not isinstance(self.consecutive_silences_for_stuck, int)
        ):
            raise TypeError("consecutive_silences_for_stuck must be an int")
        if self.consecutive_silences_for_stuck < 2:
            raise ValueError("consecutive_silences_for_stuck must be at least 2")
        _require_positive_float(self.long_silence_seconds, "long_silence_seconds")
        if (
            isinstance(self.low_confidence_threshold, bool)
            or not isinstance(self.low_confidence_threshold, (int, float))
        ):
            raise TypeError("low_confidence_threshold must be a number")
        if not 0 < self.low_confidence_threshold <= 1:
            raise ValueError(
                "low_confidence_threshold must be greater than 0 and at most 1"
            )

        phrases = self.help_phrases
        if isinstance(phrases, str) or not phrases:
            raise ValueError("help_phrases must be a non-empty iterable of strings")
        normalized: list[str] = []
        for phrase in phrases:
            if not isinstance(phrase, str) or not phrase.strip():
                raise ValueError("help_phrases must contain non-empty strings")
            normalized.append(phrase.strip())
        object.__setattr__(self, "help_phrases", tuple(normalized))

    @classmethod
    def from_env(cls) -> SignalConfig:
        """Build a config from defaults plus the ``CC_*`` environment overrides."""
        return cls(
            consecutive_fluent_for_upgrade=_env_int(
                FLUENT_UPGRADE_STREAK_ENV, DEFAULT_FLUENT_UPGRADE_STREAK
            ),
            consecutive_silences_for_stuck=_env_int(
                STUCK_SILENCE_STREAK_ENV, DEFAULT_STUCK_SILENCE_STREAK
            ),
            long_silence_seconds=_env_float(
                LONG_SILENCE_SECONDS_ENV, DEFAULT_LONG_SILENCE_SECONDS
            ),
            low_confidence_threshold=_env_float(
                LOW_CONFIDENCE_THRESHOLD_ENV, DEFAULT_LOW_CONFIDENCE_THRESHOLD
            ),
        )


@dataclass(frozen=True)
class TurnRecord:
    """One classified child turn, ready for the session report."""

    seq: int
    signal: TurnSignal
    transcript: str
    confidence: float | None
    start: float
    end: float


@dataclass(frozen=True)
class SilenceRecord:
    """One observed silence (not a child turn) and its classification."""

    duration: float
    signal: TurnSignal


@dataclass(frozen=True)
class LevelChangeEvent:
    """One level transition, in the shape the session report needs."""

    at: float
    from_level: int
    to_level: int
    reason: str = "auto_upgrade"

    def as_dict(self) -> dict[str, object]:
        """Project onto the report schema's ``at`` / ``from`` / ``to`` keys."""
        return {
            "at": self.at,
            "from": self.from_level,
            "to": self.to_level,
            "reason": self.reason,
        }


def classify_utterance(utterance: Utterance, config: SignalConfig) -> TurnSignal:
    """Classify one finalized utterance from text, confidence and timestamps."""
    transcript = utterance.transcript.strip()
    if not transcript:
        return TurnSignal.PENDING

    if _contains_cjk(transcript):
        if _contains_help_phrase(transcript, config.help_phrases):
            return TurnSignal.HELP
        return TurnSignal.PARTIAL_SUCCESS

    if _is_low_confidence(utterance.confidence, config.low_confidence_threshold):
        return TurnSignal.STUCK
    return TurnSignal.FLUENT


class SignalClassifier:
    """Stateful classifier/history behind one ``ChildEnglishProfile`` session."""

    def __init__(
        self,
        config: SignalConfig | None = None,
        *,
        initial_level: int = MIN_LEVEL,
    ) -> None:
        validate_level(initial_level)
        self._config = config or SignalConfig.from_env()
        self._level = initial_level
        self._turns: list[TurnRecord] = []
        self._silences: list[SilenceRecord] = []
        self._level_changes: list[LevelChangeEvent] = []
        self._fluent_streak = 0
        self._silence_streak = 0
        self._last_signal: TurnSignal | None = None

    @property
    def config(self) -> SignalConfig:
        return self._config

    @property
    def level(self) -> int:
        return self._level

    @property
    def level_changes(self) -> tuple[LevelChangeEvent, ...]:
        return tuple(self._level_changes)

    @property
    def turns(self) -> tuple[TurnRecord, ...]:
        return tuple(self._turns)

    @property
    def silences(self) -> tuple[SilenceRecord, ...]:
        return tuple(self._silences)

    @property
    def last_signal(self) -> TurnSignal | None:
        return self._last_signal

    @property
    def stuck_count(self) -> int:
        """Help requests plus stuck turns/silences, per the report schema."""
        turns = sum(
            1
            for turn in self._turns
            if turn.signal in (TurnSignal.HELP, TurnSignal.STUCK)
        )
        silences = sum(
            1 for silence in self._silences if silence.signal is TurnSignal.STUCK
        )
        return turns + silences

    def on_utterance(self, utterance: Utterance) -> TurnSignal:
        """Classify and record one finalized child turn."""
        signal = classify_utterance(utterance, self._config)
        self._turns.append(
            TurnRecord(
                seq=len(self._turns) + 1,
                signal=signal,
                transcript=utterance.transcript,
                confidence=utterance.confidence,
                start=utterance.start,
                end=utterance.end,
            )
        )
        # Any finalized utterance breaks a run of silences, even a stuck one.
        self._silence_streak = 0
        self._last_signal = signal
        self._track_fluent_streak(signal, at=utterance.end)
        return signal

    def on_silence(self, duration: float) -> TurnSignal:
        """Classify an observed silence.

        Below ``long_silence_seconds`` this is ``PENDING`` and breaks a long
        silence streak. At/above it the streak grows; the configured consecutive
        count turns the signal ``STUCK``. The config enforces a count of at
        least two, so one silence is never stuck. The gateway also reports long
        response latency through this event, including the gap before a resumed
        utterance.
        """
        if duration >= self._config.long_silence_seconds:
            self._silence_streak += 1
            signal = (
                TurnSignal.STUCK
                if self._silence_streak
                >= self._config.consecutive_silences_for_stuck
                else TurnSignal.PENDING
            )
        else:
            self._silence_streak = 0
            signal = TurnSignal.PENDING

        self._silences.append(SilenceRecord(duration=duration, signal=signal))
        self._last_signal = signal
        # Silence is not fluent, so it breaks the run that drives upgrades.
        self._fluent_streak = 0
        return signal

    def _track_fluent_streak(self, signal: TurnSignal, *, at: float) -> None:
        """Upgrade one level per configured run of fluent turns.

        Only fluent signals can move the level; help/stuck/pending signals reset
        the run and can never lower it. Upgrades stop at L5 with no no-op event.
        """
        if signal is not TurnSignal.FLUENT:
            self._fluent_streak = 0
            return

        self._fluent_streak += 1
        if self._fluent_streak < self._config.consecutive_fluent_for_upgrade:
            return

        self._fluent_streak = 0
        if self._level >= MAX_LEVEL:
            return
        event = LevelChangeEvent(
            at=at,
            from_level=self._level,
            to_level=self._level + 1,
        )
        self._level = event.to_level
        self._level_changes.append(event)


def _contains_cjk(text: str) -> bool:
    return any(
        start <= ord(character) <= end
        for character in text
        for start, end in _CJK_RANGES
    )


def _contains_help_phrase(text: str, phrases: tuple[str, ...]) -> bool:
    compact = "".join(text.casefold().split())
    return any(
        phrase and "".join(phrase.casefold().split()) in compact
        for phrase in phrases
    )


def _is_low_confidence(confidence: float | None, threshold: float) -> bool:
    """Low only when the provider reported a positive confidence below threshold.

    ``None`` (and the non-positive placeholder the Aliyun plugin emits before
    the gateway normalizes it) means "not reported", never "low".
    """
    return confidence is not None and 0 < confidence < threshold


def _require_positive_int(value: object, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int")
    if value <= 0:
        raise ValueError(f"{field} must be a positive integer")


def _require_positive_float(value: object, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    if value <= 0:
        raise ValueError(f"{field} must be a positive number")


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None
