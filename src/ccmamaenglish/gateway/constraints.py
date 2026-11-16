"""Gateway-side guardrail over one level's ``ConstraintCard``.

The business rules stay in the profile: this module receives a card, never the
profile's state. It has three public pieces:

* :func:`validate_sentence` -- a pure check over the ticket's three dimensions
  (sentence pattern, vocabulary pool, soft sentence-length boundary).
* :class:`ConstraintGuard` -- compliant text passes untouched; a violating
  sentence gets **at most one** async rewrite; if the rewrite is still
  non-compliant (or fails) the guard emits a deterministic safe template built
  from the card, which is guaranteed compliant.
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

from ..profiles.base import ConstraintCard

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

# One token; contractions count as one word.
_WORD_RE = re.compile(r"[a-z]+(?:'[a-z]+)?")
# A pattern slot such as ``[n]`` matches one to three words ("apple", "red apple").
_SLOT_TEXT = r"[a-z]+(?:'[a-z]+)?(?: [a-z]+(?:'[a-z]+)?){0,2}"
_SLOT_OR_ELLIPSIS_RE = re.compile(r"(\[[^\]]+\]|\.\.\.)")
_ELLIPSIS_RE = re.compile(r"\[[^\]]+\]|\.\.\.")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?。！？])\s+")


class Violation(str, Enum):
    """Machine-checkable reason a sentence was rejected."""

    PATTERN = "pattern"
    VOCABULARY = "vocabulary"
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
    return set(_WORD_RE.findall(_ELLIPSIS_RE.sub(" ", _normalize(pattern))))


def _allowed_words(card: ConstraintCard) -> set[str]:
    allowed = set(FUNCTION_WORDS)
    for entry in card.vocabulary:
        allowed.update(_WORD_RE.findall(_normalize(entry)))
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
    words = _WORD_RE.findall(normalized)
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
        f"Keep it to at most {card.max_sentence_length} words.\n"
        f"Offending sentence: {text}\n"
    )


def safe_template(card: ConstraintCard) -> str:
    """Build a deterministic, guaranteed-compliant utterance from the card.

    The first pattern is filled with vocabulary words (slots and the open-ended
    ``...`` alike). Because it is derived from the card's own pattern and pool,
    the result satisfies :func:`validate_sentence`; the test suite asserts that
    for every real level.
    """
    vocabulary = [
        word
        for entry in card.vocabulary
        for word in _WORD_RE.findall(_normalize(entry))
    ]
    if not vocabulary:
        vocabulary = ["it"]

    index = 0

    def fill_slot(_match: re.Match[str]) -> str:
        nonlocal index
        word = vocabulary[index % len(vocabulary)]
        index += 1
        return word

    filled = re.sub(r"\[[^\]]+\]", fill_slot, _normalize(card.sentence_patterns[0]))
    # Never leave ``...`` empty: an empty tail can strand punctuation and make
    # the sentence look like a truncation, and a vocabulary word keeps the
    # result pattern-matching.
    filled = filled.replace("...", vocabulary[-1])
    return filled[:1].upper() + filled[1:]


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
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.card = card
        self.rewriter = rewriter
        self.stats = ConstraintStats()
        self._clock = clock

    async def process_sentence(self, sentence: str) -> GuardedSentence:
        """Return the sentence to speak and record what it cost."""
        text = sentence.strip()
        validation = validate_sentence(self.card, text)
        self.stats.sentences += 1
        if validation.compliant:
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
        return GuardedSentence(
            text=safe_template(self.card),
            validation=validation,
            rewritten=rewritten,
            used_fallback=True,
        )

    async def stream(self, text: AsyncIterable[str]) -> AsyncIterator[str]:
        """Guard a streaming LLM reply sentence by sentence."""
        async for sentence in _iter_sentences(text):
            guarded = await self.process_sentence(sentence)
            yield guarded.text + " "

    def log_summary(self, level: int) -> None:
        """Log per-turn rewrite count and latency for TTFT impact tracking."""
        logger.info(
            "constraint guard turn: level=%d sentences=%d rewrites=%d "
            "fallbacks=%d rewrite_latency_ms=%.1f",
            level,
            self.stats.sentences,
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
