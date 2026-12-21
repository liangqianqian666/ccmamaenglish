"""Gateway-side constraint validation, one-shot rewrite, and safe fallback.

These tests exercise the module through its public surface only: the pure
validator, the guard's sentence processing, the streaming adapter, and the
gateway agent's TTS seam. All rewrites use fakes; no audio or network is
involved.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from livekit.agents import Agent, ModelSettings

from ccmamaenglish.gateway.constraints import (
    ConstraintGuard,
    ValidationResult,
    Violation,
    build_rewrite_prompt,
    safe_template,
    safe_utterances,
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


def test_adjacent_word_repetition_is_reported_even_when_pattern_fits() -> None:
    card = load_constraint_book().card(5)

    result = validate_sentence(card, "I went to yesterday yesterday.")

    assert result.matched_pattern == "I went to [place] yesterday."
    assert result.violations == (Violation.REPETITION,)


def test_length_is_a_soft_boundary_not_a_per_word_truncation() -> None:
    card = _card(
        sentence_patterns=("I like [n] because ...",),
        vocabulary=("apple", "big", "and"),
        max_sentence_length=4,
    )

    at_boundary = validate_sentence(card, "I like apple because big and.")
    over_boundary = validate_sentence(card, "I like apple because big and like.")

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


def test_invalid_curated_fallback_line_is_filtered_out() -> None:
    card = _card(fallback_utterances=("The dinosaur is dancing.",))

    lines = safe_utterances(card)

    assert lines == (safe_template(card),)
    assert "dinosaur" not in lines[0]


def test_every_real_level_ships_natural_compliant_fallback_utterances() -> None:
    book = load_constraint_book()

    for level in range(1, 6):
        card = book.card(level)
        lines = safe_utterances(card)

        assert card.fallback_utterances, f"level {level} has no curated fallbacks"
        assert len(lines) >= 3, f"level {level} needs enough lines to avoid repeats"
        for line in lines:
            result = validate_sentence(card, line)
            words = line.casefold().split()
            assert result.compliant, f"level {level} fallback {line!r}: {result}"
            assert all(
                left != right for left, right in zip(words, words[1:])
            ), f"level {level} fallback repeats a word mechanically: {line!r}"


def test_mechanical_template_never_repeats_a_literal_pattern_word() -> None:
    # Regression for the Level 5 bug: filling ``[place]`` with "yesterday"
    # produced "I went to yesterday yesterday.".
    card = ConstraintCard(
        sentence_patterns=("I went to [place] yesterday.",),
        vocabulary=("yesterday", "tomorrow", "played", "park"),
        max_sentence_length=20,
        speed=1.0,
    )

    line = safe_template(card)

    assert "yesterday yesterday" not in line.casefold()
    assert validate_sentence(card, line).compliant is True


def test_level_five_fallbacks_talk_about_the_past_naturally() -> None:
    card = load_constraint_book().card(5)
    lines = [line.casefold() for line in safe_utterances(card)]

    assert "I went to yesterday yesterday." not in safe_utterances(card)
    assert any("yesterday" in line for line in lines)
    assert any(line.endswith("?") for line in lines)


def test_fallback_offset_rotates_lines_across_turns() -> None:
    card = load_constraint_book().card(5)
    lines = safe_utterances(card)

    first = asyncio.run(
        ConstraintGuard(card).process_sentence("The dinosaur is dancing.")
    )
    second = asyncio.run(
        ConstraintGuard(card, fallback_offset=1).process_sentence(
            "The dinosaur is dancing."
        )
    )

    assert first.text == lines[0]
    assert second.text == lines[1]


def test_consecutive_fallbacks_rotate_instead_of_repeating() -> None:
    card = load_constraint_book().card(5)
    guard = ConstraintGuard(card, FakeRewriter(reply="Still not compliant."))

    first = asyncio.run(guard.process_sentence("The dinosaur is dancing."))
    second = asyncio.run(guard.process_sentence("The dinosaur is sleeping."))

    assert first.used_fallback is True
    assert second.used_fallback is True
    assert first.text != second.text
    assert first.text == safe_utterances(card)[0]
    assert second.text == safe_utterances(card)[1]


# ---------------------------------------------------------------------------
# Guard: compliant passthrough, one rewrite, safe fallback
# ---------------------------------------------------------------------------


def test_guard_off_speaks_a_natural_greeting_untouched() -> None:
    rewriter = FakeRewriter(reply="It's a big apple.")
    guard = ConstraintGuard(_card(), rewriter, mode="off")

    guarded = asyncio.run(
        guard.process_sentence("Hello! It's so good to chat with you today.")
    )

    assert guarded.text == "Hello! It's so good to chat with you today."
    assert guarded.rewritten is False
    assert guarded.used_fallback is False
    assert rewriter.prompts == []


def test_guard_soft_mode_counts_but_never_rewrites() -> None:
    # The real-device loop: a warm reply was rewritten into a canned pattern.
    # Soft mode must keep the warm words and only record non-compliance.
    rewriter = FakeRewriter(reply="I went to the park yesterday.")
    guard = ConstraintGuard(_card(), rewriter, mode="soft")

    text = "Yay! I'm so happy you're happy. Did you play with a toy?"
    guarded = asyncio.run(guard.process_sentence(text))

    assert guarded.text == text
    assert guarded.rewritten is False
    assert guarded.used_fallback is False
    assert rewriter.prompts == []
    assert guard.stats.noncompliant == 1


def test_stream_speaks_each_sentence_at_most_once() -> None:
    guard = ConstraintGuard(_card(), mode="off")

    output = asyncio.run(
        _collect(
            guard,
            ["Hello! ", "Hello! ", "How are you? ", "How are you?"],
        )
    )
    joined = "".join(output).casefold()

    assert joined.count("hello") == 1
    assert joined.count("how are you") == 1


def test_stream_dedupes_repeated_fallback_lines() -> None:
    card = ConstraintCard(
        sentence_patterns=("It's a [n].",),
        vocabulary=("apple",),
        max_sentence_length=4,
        speed=1.0,
    )
    guard = ConstraintGuard(card)

    output = asyncio.run(
        _collect(
            guard,
            ["The dinosaur is dancing. ", "The dinosaur is sleeping."],
        )
    )
    joined = "".join(output)

    assert joined.casefold().count("it's a") == 1
    assert guard.stats.fallbacks == 2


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


def test_mechanically_repeated_llm_sentence_is_never_spoken() -> None:
    # The reported Level 5 failure: the pattern and vocabulary both accept
    # "yesterday" in the ``[place]`` slot, so without the repetition check the
    # guard would pass this stutter straight to TTS.
    card = load_constraint_book().card(5)
    guard = ConstraintGuard(card)

    guarded = asyncio.run(
        guard.process_sentence("I went to yesterday yesterday.")
    )

    assert guarded.used_fallback is True
    assert "yesterday yesterday" not in guarded.text.casefold()
    assert guarded.text == safe_utterances(card)[0]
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


def test_first_sentence_streams_word_by_word_before_the_boundary() -> None:
    async def scenario() -> tuple[str, str]:
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def source() -> AsyncIterator[str]:
            while True:
                item = await queue.get()
                if item is None:
                    return
                yield item

        guard = ConstraintGuard(_card(), mode="off")
        stream = guard.stream(source())

        # No sentence boundary has arrived yet: the first words must not wait.
        await queue.put("Hello ")
        first = await asyncio.wait_for(anext(stream), timeout=1.0)
        await queue.put("there! How ")
        await queue.put("are you?")
        await queue.put(None)
        rest = "".join([piece async for piece in stream])
        return first, rest

    first, rest = asyncio.run(scenario())

    assert first == "Hello "
    assert "there! How " in rest
    assert "are you?" in rest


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


@pytest.mark.parametrize("mode", ["off", "soft"])
def test_gateway_non_strict_modes_speak_the_reply_untouched(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    # Regression for the real-device loop: the transcript showed a warm reply
    # while TTS spoke a rewritten canned sentence. Only ``strict`` may rewrite.
    card = _card()
    profile = SpyProfile(constraint_cards={2: card})
    rewriter = FakeRewriter(reply="It's a big apple.")
    instruction = replace(profile.on_session_start(), guard_mode=mode)  # type: ignore[arg-type]
    agent = GatewayAgent(
        profile=profile,
        instruction=instruction,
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

    reply = "Yay! I'm so happy you're happy. Did you play with a toy?"

    async def run() -> None:
        async for _ in agent.tts_node(_source([reply]), ModelSettings()):
            pass

    asyncio.run(run())

    joined = "".join(captured).strip()
    assert joined == reply
    assert rewriter.prompts == []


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
