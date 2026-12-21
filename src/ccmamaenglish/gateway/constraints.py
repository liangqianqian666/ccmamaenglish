"""Gateway-side guardrail over one level's ``ConstraintCard``.

The business rules stay in the profile: this module receives a card, never the
profile's state. It has three public pieces:

* :func:`validate_sentence` -- a pure check over four dimensions (sentence
  pattern, vocabulary pool, adjacent-word repetition, and the soft
  sentence-length boundary).
* :class:`ConstraintGuard` -- compliant text passes untouched; a violating
  sentence gets **at most one** async rewrite; if the rewrite is still
  non-compliant (or fails) the guard emits deterministic fallback lines from the
  card. Curated lines rotate so one reply never repeats the same fallback.
* :class:`LLMSentenceRewriter` -- the real rewriter, backed by the session's
  Qwen LLM through LiveKit's ``llm.LLM`` seam.

Design thresholds (also recorded in ARCHITECTURE.md §7 item 3):

* **Patterns and vocabulary are the primary guard.** A sentence must full-match
  one of the card's slot patterns, and every content word must be in the card's
  vocabulary pool (simple plural/past/``-ing`` inflections accepted). A small
  closed-class function-word set plus words that appear literally in the
  patterns are always allowed.
* **Length is a soft boundary.** ``max_sentence_length`` is the target; a
  sentence is only rejected after ``max_sentence_length + LENGTH_GRACE_WORDS``.
  This deliberately avoids the per-sentence numeric truncation the ADR warns
  about (which produces telegraph-style speech).
* **Adjacent repetition is a hard failure.** A sentence containing the same
  word twice in a row ("I went to yesterday yesterday.") is rejected even when
  its pattern and vocabulary otherwise fit: a slot can be filled with a
  literally valid but nonsensical word, and speaking that stutter is worse than
  one rewrite or a curated fallback.

The validator is synchronous and deterministic. Only the injected rewriter does
I/O, which keeps the seam testable with fakes.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import AsyncIterable, AsyncIterator, Callable
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from typing import Protocol, runtime_checkable

from livekit.agents import llm

from .._util import CONTRACTION_WORD_RE
from ..profiles.base import ConstraintCard, GuardMode

logger = logging.getLogger(__name__)

#: Soft length tolerance beyond the card's ``max_sentence_length``.
LENGTH_GRACE_WORDS = 2

#: Closed-class words that are unavoidable regardless of the vocabulary pool.
FUNCTION_WORDS = frozenset(
    {
        "a",
        "am",
        "an",
        "are",
        "be",
        "can",
        "did",
        "do",
        "does",
        "he",
        "her",
        "his",
        "i",
        "is",
        "it",
        "it's",
        "my",
        "of",
        "our",
        "she",
        "that",
        "the",
        "their",
        "these",
        "they",
        "this",
        "those",
        "to",
        "was",
        "we",
        "were",
        "you",
        "your",
    }
)

# A pattern slot such as ``[n]`` matches one to three words ("apple", "red apple").
_SLOT_TEXT = r"[a-z]+(?:'[a-z]+)?(?: [a-z]+(?:'[a-z]+)?){0,2}"
_SLOT_OR_ELLIPSIS_RE = re.compile(r"(\[[^\]]+\]|\.\.\.)")
_ELLIPSIS_RE = re.compile(r"\[[^\]]+\]|\.\.\.")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?。！？])\s+")


class Violation(str, Enum):
    """Machine-checkable reason a sentence was rejected."""

    PATTERN = "pattern"
    VOCABULARY = "vocabulary"
    REPETITION = "repetition"
    LENGTH = "length"


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of validating one sentence against one constraint card."""

    sentence: str
    word_count: int
    length_limit: int
    matched_pattern: str | None
    violations: tuple[Violation, ...]
    offending_words: tuple[str, ...] = ()

    @property
    def compliant(self) -> bool:
        """Whether the sentence satisfies every constraint dimension."""
        return not self.violations


@dataclass(frozen=True)
class GuardedSentence:
    """One sentence after validation and (if needed) rewrite/fallback."""

    text: str
    validation: ValidationResult
    rewritten: bool = False
    used_fallback: bool = False


@dataclass
class ConstraintStats:
    """Per-turn counters recorded for TTFT/impact reporting."""

    sentences: int = 0
    noncompliant: int = 0
    rewrites: int = 0
    fallbacks: int = 0
    rewrite_latency_seconds: float = 0.0


@runtime_checkable
class SentenceRewriter(Protocol):
    """Injected async rewriter; receives the complete rewrite prompt."""

    async def rewrite(self, prompt: str) -> str:
        """Return a replacement sentence (or an empty string on no answer)."""
        ...


def _normalize(text: str) -> str:
    """Lowercase, normalize curly quotes, and collapse whitespace."""
    text = text.replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", text).strip().lower()


@lru_cache(maxsize=None)
def _pattern_regex(pattern: str) -> re.Pattern[str]:
    """Compile a slot pattern into an anchored regular expression."""
    parts: list[str] = []
    for part in _SLOT_OR_ELLIPSIS_RE.split(_normalize(pattern)):
        if not part:
            continue
        if part.startswith("[") and part.endswith("]"):
            parts.append(_SLOT_TEXT)
        elif part == "...":
            parts.append(".*")
        else:
            parts.append(re.escape(part))
    return re.compile("".join(parts))


def _pattern_literal_words(pattern: str) -> set[str]:
    """Words that are part of the pattern skeleton, not its slots."""
    return set(CONTRACTION_WORD_RE.findall(_ELLIPSIS_RE.sub(" ", _normalize(pattern))))


def _allowed_words(card: ConstraintCard) -> set[str]:
    allowed = set(FUNCTION_WORDS)
    for entry in card.vocabulary:
        allowed.update(CONTRACTION_WORD_RE.findall(_normalize(entry)))
    for pattern in card.sentence_patterns:
        allowed.update(_pattern_literal_words(pattern))
    return allowed


def _lemma_candidates(word: str) -> tuple[str, ...]:
    """Return the word plus simple inflections the vocabulary pool implies."""
    candidates = [word]
    if len(word) > 3:
        if word.endswith("ies"):
            candidates.append(word[:-3] + "y")
        if word.endswith("es"):
            candidates.append(word[:-2])
        if word.endswith("s") and not word.endswith("ss"):
            candidates.append(word[:-1])
        if word.endswith("ed"):
            candidates.append(word[:-2])
            candidates.append(word[:-1])
        if word.endswith("ing"):
            candidates.append(word[:-3])
            candidates.append(word[:-3] + "e")
    return tuple(candidates)


def _is_allowed(word: str, allowed: set[str]) -> bool:
    return any(candidate in allowed for candidate in _lemma_candidates(word))


def validate_sentence(card: ConstraintCard, text: str) -> ValidationResult:
    """Check one sentence against pattern, vocabulary, and soft length."""
    normalized = _normalize(text)
    words = CONTRACTION_WORD_RE.findall(normalized)
    length_limit = card.max_sentence_length + LENGTH_GRACE_WORDS

    matched_pattern = next(
        (
            pattern
            for pattern in card.sentence_patterns
            if _pattern_regex(pattern).fullmatch(normalized)
        ),
        None,
    )

    violations: list[Violation] = []
    if matched_pattern is None:
        violations.append(Violation.PATTERN)

    allowed = _allowed_words(card)
    offending_words = tuple(
        dict.fromkeys(word for word in words if not _is_allowed(word, allowed))
    )
    if offending_words:
        violations.append(Violation.VOCABULARY)

    if any(left == right for left, right in zip(words, words[1:])):
        violations.append(Violation.REPETITION)

    if len(words) > length_limit:
        violations.append(Violation.LENGTH)

    return ValidationResult(
        sentence=text,
        word_count=len(words),
        length_limit=length_limit,
        matched_pattern=matched_pattern,
        violations=tuple(violations),
        offending_words=offending_words,
    )


def build_rewrite_prompt(card: ConstraintCard, text: str) -> str:
    """Build the one-shot rewrite prompt, carrying the card and the sentence."""
    patterns = "\n".join(f"- {pattern}" for pattern in card.sentence_patterns)
    vocabulary = ", ".join(card.vocabulary)
    return (
        "Rewrite one English sentence for a young child.\n"
        "Return only the rewritten sentence, with no quotes or explanation.\n"
        "It must match at least one of these sentence patterns:\n"
        f"{patterns}\n"
        f"Use only words from this vocabulary pool: {vocabulary}\n"
        "Closed-class grammar words (articles, pronouns, is/are/do) are allowed.\n"
        "Use natural, grammatically correct English.\n"
        "Do not repeat the same word twice in a row.\n"
        f"Keep it to at most {card.max_sentence_length} words.\n"
        f"Offending sentence: {text}\n"
    )


def _collapse_adjacent_duplicates(text: str) -> str:
    """Drop immediately repeated words ("yesterday yesterday" -> "yesterday").

    The mechanical template can otherwise fill a slot with a word that the
    pattern already contains, which sounds like a stutter. Curated fallback
    lines never need this, but it keeps arbitrary cards safe.
    """
    words: list[str] = []
    previous: str | None = None
    for word in text.split():
        if word != previous:
            words.append(word)
        previous = word
    return " ".join(words)


def _mechanical_template(card: ConstraintCard) -> str:
    """Fill the first pattern with vocabulary words, avoiding literal repeats."""
    vocabulary = [
        word
        for entry in card.vocabulary
        for word in CONTRACTION_WORD_RE.findall(_normalize(entry))
    ]
    if not vocabulary:
        vocabulary = ["it"]

    pattern = card.sentence_patterns[0]
    literal_words = _pattern_literal_words(pattern)
    # Never fill ``[place]`` with "yesterday" when the pattern already says
    # "yesterday"; prefer words that add information and cannot duplicate the
    # sentence skeleton. Fall back to the whole pool if every word is literal.
    fillers = [word for word in vocabulary if word not in literal_words] or vocabulary
    # "It's a [n]." must not become "It's a apple.": when the pattern already
    # contains the article "a", prefer a consonant-initial filler.
    if "a" in literal_words:
        fillers = [
            word for word in fillers if word[:1] not in "aeiou"
        ] or fillers

    index = 0

    def fill_slot(_match: re.Match[str]) -> str:
        nonlocal index
        word = fillers[index % len(fillers)]
        index += 1
        return word

    filled = re.sub(r"\[[^\]]+\]", fill_slot, _normalize(pattern))
    # Never leave ``...`` empty: an empty tail can strand punctuation and make
    # the sentence look like a truncation, and a vocabulary word keeps the
    # result pattern-matching.
    filled = filled.replace("...", fillers[-1])
    filled = _collapse_adjacent_duplicates(filled)
    return filled[:1].upper() + filled[1:]


def safe_utterances(card: ConstraintCard) -> tuple[str, ...]:
    """Return the deterministic, guaranteed-compliant fallback lines.

    Real cards ship curated, natural lines that read like a teacher would
    actually speak. They are re-validated here, so a bad data edit can never
    reach TTS. Cards without usable lines (stubs, synthetic cards) get one
    mechanically generated line derived from the card's own pattern and pool.
    """
    curated = tuple(
        line
        for line in card.fallback_utterances
        if validate_sentence(card, line).compliant
    )
    if curated:
        return curated
    return (_mechanical_template(card),)


def safe_template(card: ConstraintCard) -> str:
    """Return the first safe fallback line for ``card``."""
    return safe_utterances(card)[0]


def _sentence_key(text: str) -> str:
    """Normalize a sentence for whole-sentence duplicate suppression."""
    return _normalize(text).strip(" .!?。！？")


async def _iter_sentences(text: AsyncIterable[str]) -> AsyncIterator[str]:
    """Split a token stream into sentences without waiting for the stream end."""
    buffer = ""
    async for chunk in text:
        buffer += chunk
        cursor = 0
        for match in _SENTENCE_BOUNDARY_RE.finditer(buffer):
            sentence = buffer[cursor : match.start()].strip()
            cursor = match.end()
            if sentence:
                yield sentence
        buffer = buffer[cursor:]
    remainder = buffer.strip()
    if remainder:
        yield remainder


class ConstraintGuard:
    """Validate, rewrite at most once, and fall back safely, per sentence."""

    def __init__(
        self,
        card: ConstraintCard,
        rewriter: SentenceRewriter | None = None,
        *,
        mode: GuardMode = "strict",
        fallback_offset: int = 0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.card = card
        self.rewriter = rewriter
        self.mode = mode
        self.stats = ConstraintStats()
        self._clock = clock
        # Rotate through the curated lines so two rejected sentences in the
        # same reply do not produce the same fallback twice. The gateway also
        # carries the offset across turns, so consecutive replies do not open
        # with the same fallback line.
        self._fallback_index = fallback_offset

    async def process_sentence(self, sentence: str) -> GuardedSentence:
        """Return the sentence to speak and record what it cost."""
        text = sentence.strip()
        validation = validate_sentence(self.card, text)
        self.stats.sentences += 1
        if not validation.compliant:
            self.stats.noncompliant += 1
        # Only the legacy strict mode may rewrite. ``off`` and ``soft`` both
        # speak the reply as the LLM wrote it: the child profile shapes the
        # level through prompts, and a natural sentence must never be replaced
        # by a canned pattern or fallback line.
        if self.mode != "strict" or validation.compliant:
            return GuardedSentence(text=text, validation=validation)

        if self.rewriter is None:
            return self._fall_back(validation, rewritten=False)

        prompt = build_rewrite_prompt(self.card, text)
        started_at = self._clock()
        rewritten = ""
        try:
            rewritten = await self.rewriter.rewrite(prompt)
        except Exception:  # noqa: BLE001 - a failed rewrite must not break audio
            logger.exception("constraint rewrite failed; using safe template")
        finally:
            self.stats.rewrites += 1
            self.stats.rewrite_latency_seconds += max(
                0.0, self._clock() - started_at
            )

        candidate = (rewritten or "").strip().strip("\"'").strip()
        if candidate and validate_sentence(self.card, candidate).compliant:
            return GuardedSentence(
                text=candidate, validation=validation, rewritten=True
            )
        return self._fall_back(validation, rewritten=True)

    def _fall_back(
        self, validation: ValidationResult, *, rewritten: bool
    ) -> GuardedSentence:
        self.stats.fallbacks += 1
        lines = safe_utterances(self.card)
        text = lines[self._fallback_index % len(lines)]
        self._fallback_index += 1
        return GuardedSentence(
            text=text,
            validation=validation,
            rewritten=rewritten,
            used_fallback=True,
        )

    async def stream(self, text: AsyncIterable[str]) -> AsyncIterator[str]:
        """Guard a streaming LLM reply, speaking each sentence at most once.

        Whole-sentence dedupe is the final line of defence against a repeated
        greeting/fallback being synthesized twice in one reply, in every guard
        mode.

        In the production guard modes (``off`` / ``soft``) the first sentence
        streams word by word so TTS starts on the first token; dedupe applies
        from the second sentence on (ADR-0010 accepts a rare repeated opening
        line). ``strict`` keeps sentence-by-sentence validation for every
        sentence because a rewrite needs the complete sentence first.
        """
        spoken: set[str] = set()
        if self.mode == "strict":
            async for sentence in _iter_sentences(text):
                async for piece in self._guarded_piece(sentence, spoken):
                    yield piece
            return

        buffer = ""
        emitted = 0
        streaming_first = True
        async for chunk in text:
            if not chunk:
                continue
            buffer += chunk
            if streaming_first:
                match = _SENTENCE_BOUNDARY_RE.search(buffer)
                if match is None:
                    yield buffer[emitted:]
                    emitted = len(buffer)
                    continue
                yield buffer[emitted : match.end()]
                first_sentence = buffer[: match.start()].strip()
                if first_sentence:
                    await self.process_sentence(first_sentence)
                    key = _sentence_key(first_sentence)
                    if key:
                        spoken.add(key)
                streaming_first = False
                buffer = buffer[match.end() :]
                emitted = 0
            while (boundary := _SENTENCE_BOUNDARY_RE.search(buffer)) is not None:
                sentence = buffer[: boundary.start()].strip()
                buffer = buffer[boundary.end() :]
                if not sentence:
                    continue
                async for piece in self._guarded_piece(sentence, spoken):
                    yield piece
        remainder = buffer.strip()
        if remainder:
            if streaming_first:
                # The single-sentence reply was already streamed word by word.
                await self.process_sentence(remainder)
                return
            async for piece in self._guarded_piece(remainder, spoken):
                yield piece

    async def _guarded_piece(
        self, sentence: str, spoken: set[str]
    ) -> AsyncIterator[str]:
        """Guard one sentence and yield it unless its text was already spoken."""
        guarded = await self.process_sentence(sentence)
        key = _sentence_key(guarded.text)
        if not key or key in spoken:
            return
        spoken.add(key)
        yield guarded.text + " "

    def log_summary(self, level: int) -> None:
        """Log per-turn rewrite count and latency for TTFT impact tracking."""
        logger.info(
            "constraint guard turn: level=%d mode=%s sentences=%d "
            "noncompliant=%d rewrites=%d fallbacks=%d rewrite_latency_ms=%.1f",
            level,
            self.mode,
            self.stats.sentences,
            self.stats.noncompliant,
            self.stats.rewrites,
            self.stats.fallbacks,
            self.stats.rewrite_latency_seconds * 1000.0,
        )


class LLMSentenceRewriter:
    """Real one-shot rewriter backed by the session's Qwen LLM."""

    def __init__(self, model: llm.LLM) -> None:
        self._model = model

    async def rewrite(self, prompt: str) -> str:
        chat_ctx = llm.ChatContext.empty()
        chat_ctx.add_message(role="system", content=prompt)
        parts: list[str] = []
        async with self._model.chat(chat_ctx=chat_ctx) as stream:
            async for chunk in stream:
                if chunk.delta is not None and chunk.delta.content:
                    parts.append(chunk.delta.content)
        return "".join(parts).strip()
