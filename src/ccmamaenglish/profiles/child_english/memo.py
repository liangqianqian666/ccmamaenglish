"""Session Memo: rule extraction and the warm-up soft hint (specs/0007).

The memo is a tiny hint from the previous session: the last Child Topic (never
a Seed Theme) plus at most a few English words the child said. Extraction is
deterministic — no model call, no raw sentences, no audio — and the hint is
only ever injected into the warm-up prompt as an unsure, soft suggestion.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..._util import WORD_RE
from ..base import (
    MEMO_MAX_ITEM_CHARS,
    MEMO_MAX_TOPICS,
    MEMO_MAX_WORDS,
    ChildMemo,
)


def extract_session_memo(
    *, child_topic: str | None, fluent_transcripts: Iterable[str]
) -> dict[str, list[str]]:
    """Build the wire-shaped memo from the session's own state."""
    return {
        "topics": _clean_topics(child_topic),
        "words": _clean_words(fluent_transcripts),
    }


def format_memo_hint(memo: ChildMemo) -> str:
    """A soft, unsure warm-up prompt line; empty when there is no memo."""
    if memo.is_empty:
        return ""
    parts: list[str] = []
    if memo.topics:
        parts.append("the topic " + ", ".join(memo.topics))
    if memo.words:
        parts.append("words like " + ", ".join(memo.words))
    return (
        "You vaguely remember from last time: the child maybe talked about "
        + " and ".join(parts)
        + ". You may mention it gently as an unsure hint if it feels natural, "
        "but never treat it as a fact or quiz the child; if the child brings "
        "up something else, follow the child right away."
    )


def _clean_topics(child_topic: str | None) -> list[str]:
    if not child_topic:
        return []
    cleaned = " ".join(child_topic.split())
    if not cleaned:
        return []
    return [_truncate(cleaned)][:MEMO_MAX_TOPICS]


def _clean_words(transcripts: Iterable[str]) -> list[str]:
    words: list[str] = []
    seen: set[str] = set()
    for transcript in transcripts:
        for raw in WORD_RE.findall(transcript):
            word = _truncate(raw.casefold())
            if not word or word in seen:
                continue
            seen.add(word)
            words.append(word)
            if len(words) >= MEMO_MAX_WORDS:
                return words
    return words


def _truncate(text: str) -> str:
    return text[:MEMO_MAX_ITEM_CHARS]
