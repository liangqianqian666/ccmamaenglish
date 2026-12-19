"""Compatibility shim for ``livekit-plugins-aliyun`` 1.8.x streaming TTS.

The plugin's ``SynthesizeStream`` splits streamed text with
``osc_data.text_stream.TextStreamSentencizer``. In the installed version that
sentencizer is a compiled extension whose ``push()`` drops every whitespace
character: ``"Like a gray cloud?"`` becomes ``"Likeagraycloud?"``. CosyVoice
then receives fused words and English pronunciation comes out garbled.

:class:`SpacingPreservingSentencizer` keeps the same tiny interface
(``push(text) -> list[str]`` and ``flush() -> list[str]``) and splits on
sentence terminators while preserving spacing. :func:`patch_aliyun_tts`
installs it on the plugin module; calling it more than once is a no-op.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

SENTENCE_TERMINATORS = frozenset(".!?;。！？；")
#: Long stretches without a terminator are split at a clause mark instead.
CLAUSE_MARKS = frozenset(",，、:")
LONG_BUFFER_LIMIT = 120


def _strip_emoji(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch) != "So")


class SpacingPreservingSentencizer:
    """Streaming sentence splitter that never drops whitespace."""

    def __init__(
        self,
        *,
        remove_emoji: bool = False,
        **_legacy_kwargs: Any,
    ) -> None:
        self._remove_emoji = remove_emoji
        self._buffer: list[str] = []

    def _clean(self, text: str) -> str:
        return _strip_emoji(text) if self._remove_emoji else text

    def _take(self) -> str:
        sentence = " ".join("".join(self._buffer).split())
        self._buffer.clear()
        # Removing an emoji can leave a space before its punctuation.
        return re.sub(r"\s+([.!?,;:。！？，；：])", r"\1", sentence)

    def push(self, text: str) -> list[str]:
        sentences: list[str] = []
        for ch in self._clean(text):
            self._buffer.append(ch)
            if ch in SENTENCE_TERMINATORS:
                sentence = self._take()
                if sentence:
                    sentences.append(sentence)
            elif (
                len(self._buffer) >= LONG_BUFFER_LIMIT
                and ch in CLAUSE_MARKS
            ):
                sentence = self._take()
                if sentence:
                    sentences.append(sentence)
        return sentences

    def flush(self) -> list[str]:
        sentence = self._take()
        return [sentence] if sentence else []


def patch_aliyun_tts() -> None:
    """Install the spacing-preserving sentencizer on the Aliyun TTS plugin."""
    from livekit.plugins.aliyun import tts as aliyun_tts

    # Duck-typed replacement: the plugin only calls push() / flush().
    aliyun_tts.TextStreamSentencizer = SpacingPreservingSentencizer  # type: ignore[misc, assignment]
