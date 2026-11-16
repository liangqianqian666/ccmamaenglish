"""Gateway-side constraint validation, one-shot rewrite, and safe fallback.

These tests exercise the module through its public surface only: the pure
validator, the guard's sentence processing, the streaming adapter, and the
gateway agent's TTS seam. All rewrites use fakes; no audio or network is
involved.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from livekit.agents import Agent, ModelSettings

from ccmamaenglish.gateway.constraints import (
    ConstraintGuard,
    ValidationResult,
    Violation,
    build_rewrite_prompt,
    safe_template,
    validate_sentence,
)
from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.profiles.base import ConstraintCard
from ccmamaenglish.profiles.child_english.constraint_cards import (
    load_constraint_book,
)
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import FakeEngine


def _card(**overrides: object) -> ConstraintCard:
    defaults: dict[str, object] = {
        "sentence_patterns": (
            "It's a [n].",
            "Is it [color/size]?",
            "Do you like [n]?",
        ),
        "vocabulary": ("apple", "banana", "red", "blue", "big", "small"),
        "max_sentence_length": 4,
        "speed": 0.65,
    }
    defaults.update(overrides)
    return ConstraintCard(**defaults)  # type: ignore[arg-type]


class FakeRewriter:
    """Records prompts and returns a canned reply (or raises)."""

    def __init__(self, reply: str = "It's a big apple.", error: Exception | None = None):
        self.reply = reply
        self.error = error
        self.prompts: list[str] = []

    async def rewrite(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.reply


async def _source(chunks: list[str]) -> AsyncIterator[str]:
    for chunk in chunks:
        yield chunk


async def _collect(
    guard: ConstraintGuard, chunks: list[str]
) -> list[str]:
    return [piece async for piece in guard.stream(_source(chunks))]


# ---------------------------------------------------------------------------
# Validator: three dimensions, machine-checkable reasons
# ---------------------------------------------------------------------------


def test_compliant_sentence_reports_no_violations() -> None:
    result = validate_sentence(_card(), "It's a red apple.")

    assert isinstance(result, ValidationResult)
    assert result.compliant is True
    assert result.violations == ()
    assert result.word_count == 4
    assert result.matched_pattern == "It's a [n]."


def test_unexpected_sentence_pattern_is_reported() -> None:
    result = validate_sentence(_card(), "The dinosaur is dancing.")

    assert result.compliant is False
    assert Violation.PATTERN in result.violations
    assert result.matched_pattern is None


def test_word_outside_the_vocabulary_pool_is_reported() -> None:
    # The pattern matches, so only the vocabulary dimension should fail.
    result = validate_sentence(_card(), "It's a dinosaur.")

    assert result.compliant is False
    assert result.matched_pattern == "It's a [n]."
    assert result.violations == (Violation.VOCABULARY,)
    assert "dinosaur" in result.offending_words


def test_plural_inflection_of_a_pool_word_is_accepted() -> None:
    result = validate_sentence(_card(), "Do you like apples?")

    assert Violation.VOCABULARY not in result.violations
    assert result.compliant is True


def test_length_is_a_soft_boundary_not_a_per_word_truncation() -> None:
    card = _card(
        sentence_patterns=("I like [n] because ...",),
        vocabulary=("apple", "big", "and"),
        max_sentence_length=4,
    )

    at_boundary = validate_sentence(card, "I like apple because big big.")
    over_boundary = validate_sentence(card, "I like apple because big big big.")

    # max (4) + a documented grace of 2 words; not a hard per-sentence cap.
    assert at_boundary.word_count == 6
    assert at_boundary.compliant is True
    assert over_boundary.word_count == 7
    assert over_boundary.violations == (Violation.LENGTH,)


def test_all_real_level_cards_build_a_compliant_safe_template() -> None:
    book = load_constraint_book()

    for level in range(1, 6):
        card = book.card(level)
        template = safe_template(card)
        result = validate_sentence(card, template)

        assert template, f"level {level} produced an empty template"
        assert result.compliant, f"level {level} template {template!r}: {result}"


# ---------------------------------------------------------------------------
# Guard: compliant passthrough, one rewrite, safe fallback
# ---------------------------------------------------------------------------


def test_compliant_sentence_passes_through_without_rewriting() -> None:
    rewriter = FakeRewriter()
    guard = ConstraintGuard(_card(), rewriter)

    guarded = asyncio.run(guard.process_sentence("It's a red apple."))

    assert guarded.text == "It's a red apple."
    assert guarded.rewritten is False
    assert guarded.used_fallback is False
    assert rewriter.prompts == []
    assert guard.stats.rewrites == 0
    assert guard.stats.fallbacks == 0


def test_violating_sentence_triggers_exactly_one_rewrite() -> None:
    rewriter = FakeRewriter(reply="It's a big apple.")
    guard = ConstraintGuard(_card(), rewriter)

    guarded = asyncio.run(guard.process_sentence("The dinosaur is dancing."))

    assert guarded.text == "It's a big apple."
    assert guarded.rewritten is True
    assert guarded.used_fallback is False
    assert len(rewriter.prompts) == 1
    assert guard.stats.rewrites == 1
    assert guard.stats.fallbacks == 0


def test_rewrite_prompt_carries_the_card_and_offending_text() -> None:
    card = _card()
    prompt = build_rewrite_prompt(card, "The dinosaur is dancing.")

    assert "The dinosaur is dancing." in prompt
    for pattern in card.sentence_patterns:
        assert pattern in prompt
    for word in card.vocabulary:
        assert word in prompt
    assert str(card.max_sentence_length) in prompt


def test_rewrite_that_is_still_noncompliant_falls_back_to_the_safe_template() -> None:
    card = _card()
    rewriter = FakeRewriter(reply="The dinosaur is still dancing.")
    guard = ConstraintGuard(card, rewriter)

    guarded = asyncio.run(guard.process_sentence("The dinosaur is dancing."))

    assert guarded.text == safe_template(card)
    assert guarded.rewritten is True
    assert guarded.used_fallback is True
    assert len(rewriter.prompts) == 1
    assert guard.stats.fallbacks == 1
    assert validate_sentence(card, guarded.text).compliant is True


def test_rewriter_error_falls_back_without_rising_or_looping() -> None:
    card = _card()
    rewriter = FakeRewriter(error=RuntimeError("provider down"))
    guard = ConstraintGuard(card, rewriter)

    guarded = asyncio.run(guard.process_sentence("The dinosaur is dancing."))

    assert guarded.text == safe_template(card)
    assert guarded.used_fallback is True
    assert len(rewriter.prompts) == 1
    assert guard.stats.rewrites == 1
    assert guard.stats.fallbacks == 1


def test_at_most_one_rewrite_per_sentence_even_when_the_rewriter_misbehaves() -> None:
    card = _card()
    rewriter = FakeRewriter(reply="Still wrong, still wrong.")
    guard = ConstraintGuard(card, rewriter)

    asyncio.run(guard.process_sentence("The dinosaur is dancing."))
    asyncio.run(guard.process_sentence("The dinosaur is sleeping."))

    assert len(rewriter.prompts) == 2  # one per violating sentence, never more
    assert guard.stats.rewrites == 2


def test_rewrite_latency_and_counts_are_recorded_per_guard() -> None:
    clock = iter([10.0, 10.25])

    def now() -> float:
        return next(clock)

    guard = ConstraintGuard(
        _card(), FakeRewriter(reply="It's a big apple."), clock=now
    )

    asyncio.run(guard.process_sentence("The dinosaur is dancing."))

    assert guard.stats.rewrites == 1
    assert guard.stats.rewrite_latency_seconds == 0.25


# ---------------------------------------------------------------------------
# Streaming: sentence-by-sentence, compliant text is not held back
# ---------------------------------------------------------------------------


def test_stream_guards_only_the_violating_sentence() -> None:
    rewriter = FakeRewriter(reply="It's a big apple.")
    guard = ConstraintGuard(_card(), rewriter)

    output = asyncio.run(
        _collect(
            guard,
            [
                "It's a red apple. ",
                "The dinosaur ",
                "is dancing. ",
                "Do you like banana?",
            ],
        )
    )
    joined = "".join(output)

    assert rewriter.prompts and "The dinosaur is dancing." in rewriter.prompts[0]
    assert "It's a red apple." in joined
    assert "It's a big apple." in joined
    assert "Do you like banana?" in joined
    assert guard.stats.sentences == 3
    assert guard.stats.rewrites == 1


def test_compliant_sentence_is_emitted_before_the_source_ends() -> None:
    async def scenario() -> str:
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def source() -> AsyncIterator[str]:
            while True:
                item = await queue.get()
                if item is None:
                    return
                yield item

        guard = ConstraintGuard(_card(), FakeRewriter())
        stream = guard.stream(source())

        await queue.put("It's a red apple. ")
        first = await asyncio.wait_for(anext(stream), timeout=1.0)
        await queue.put(None)
        async for _ in stream:
            pass
        return first

    first = asyncio.run(scenario())

    assert "It's a red apple." in first


# ---------------------------------------------------------------------------
# Gateway integration: constraints come only through the profile seam
# ---------------------------------------------------------------------------


class SpyProfile(StubProfile):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.card_calls: list[int] = []

    def get_constraint_card(self, level: int) -> ConstraintCard:
        self.card_calls.append(level)
        return super().get_constraint_card(level)


def test_gateway_tts_node_guards_through_the_profile_seam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    card = _card()
    profile = SpyProfile(constraint_cards={2: card})
    rewriter = FakeRewriter(reply="It's a big apple.")
    agent = GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        rewriter=rewriter,
    )
    captured: list[str] = []

    async def fake_tts_node(
        _agent: Agent, text: AsyncIterator[str], _settings: ModelSettings
    ) -> AsyncIterator[object]:
        async for chunk in text:
            captured.append(chunk)
        if False:  # pragma: no cover - makes this an async generator
            yield None

    monkeypatch.setattr(
        Agent.default, "tts_node", staticmethod(fake_tts_node)
    )

    async def run() -> list[object]:
        return [
            frame
            async for frame in agent.tts_node(
                _source(["The dinosaur is dancing. "]), ModelSettings()
            )
        ]

    asyncio.run(run())

    assert profile.card_calls == [2]
    assert len(rewriter.prompts) == 1
    assert "It's a big apple." in "".join(captured)


def test_gateway_without_a_rewriter_still_falls_back_to_a_compliant_template() -> None:
    card = _card()
    profile = SpyProfile(constraint_cards={2: card})
    agent = GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
    )
    captured: list[str] = []

    async def fake_tts_node(
        _agent: Agent, text: AsyncIterator[str], _settings: ModelSettings
    ) -> AsyncIterator[object]:
        async for chunk in text:
            captured.append(chunk)
        if False:  # pragma: no cover - makes this an async generator
            yield None

    original = Agent.default.tts_node
    Agent.default.tts_node = staticmethod(fake_tts_node)  # type: ignore[method-assign]
    try:
        async def run() -> None:
            async for _ in agent.tts_node(
                _source(["The dinosaur is dancing. "]), ModelSettings()
            ):
                pass

        asyncio.run(run())
    finally:
        Agent.default.tts_node = original  # type: ignore[method-assign]

    joined = "".join(captured)
    assert safe_template(card) in joined
    assert validate_sentence(card, joined.strip()).compliant is True
