"""Compat shim: the Aliyun plugin's streaming sentencizer must keep spaces."""

from __future__ import annotations

from ccmamaenglish.gateway.aliyun_tts_compat import (
    LONG_BUFFER_LIMIT,
    SpacingPreservingSentencizer,
    patch_aliyun_tts,
)


def _feed(sentencizer: SpacingPreservingSentencizer, tokens: list[str]):
    sentences: list[str] = []
    for token in tokens:
        sentences.extend(sentencizer.push(token))
    sentences.extend(sentencizer.flush())
    return sentences


def test_sentences_keep_their_spaces_across_streamed_tokens() -> None:
    sentencizer = SpacingPreservingSentencizer(remove_emoji=True)

    sentences = _feed(
        sentencizer,
        ["Like", " a", " gray", " cloud", "?", " Or", " like", " soft,", " fluffy", " fur", "?"],
    )

    assert sentences == ["Like a gray cloud?", "Or like soft, fluffy fur?"]


def test_flush_returns_the_unterminated_remainder() -> None:
    sentencizer = SpacingPreservingSentencizer()

    assert sentencizer.push("Hi Mia") == []
    assert sentencizer.flush() == ["Hi Mia"]
    assert sentencizer.flush() == []


def test_emoji_are_removed_when_requested() -> None:
    sentencizer = SpacingPreservingSentencizer(remove_emoji=True)

    assert _feed(sentencizer, ["So", " cute", " 😺", "!"]) == ["So cute!"]


def test_long_unterminated_text_is_split_at_a_clause_mark() -> None:
    sentencizer = SpacingPreservingSentencizer()
    text = "word " * (LONG_BUFFER_LIMIT // 4) + "more, tail"

    sentences = _feed(sentencizer, [text])

    assert len(sentences) == 2
    assert sentences[0].endswith(",")
    assert " ".join(sentences[1:]) == "tail"


def test_patch_installs_the_spacing_preserving_sentencizer() -> None:
    from livekit.plugins.aliyun import tts as aliyun_tts

    patch_aliyun_tts()
    patch_aliyun_tts()  # idempotent

    assert aliyun_tts.TextStreamSentencizer is SpacingPreservingSentencizer
    splitter = aliyun_tts.TextStreamSentencizer(remove_emoji=True)
    assert splitter.push("Hello world.") == ["Hello world."]
