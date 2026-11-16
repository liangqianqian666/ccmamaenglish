"""Child-led topics and the cold-start activity pool (ticket 08).

The topic layer answers *what to talk about*. It is deliberately independent of
the level constraint cards, which answer *how* to talk: a topic switch must
never change the level, sentence patterns, vocabulary or speed.

Two behaviors live here:

* Follow the child. When a finalized English utterance contains a content word
  (``dinosaurs``, ``I like cars``, ``my dog``), the topic becomes that word. The
  activity pool is only a cold-start fallback, never a whitelist.
* Cold start. With no child topic yet, pick an activity from the data-driven
  pool and rotate deterministically so the agent never opens twice in a row with
  the same activity.

The pool is package data (``data/activities.json``): adding or removing an
activity is a data edit, not a code edit. Later tickets (09/10) reuse
:meth:`TopicEngine.reprompt` to throw a fresh topic/activity when the child is
stuck or has gone quiet.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

DATA_PACKAGE = "ccmamaenglish.profiles.child_english"
DATA_FILE = "data/activities.json"

_WORD_RE = re.compile(r"[A-Za-z]+")

# Function words, pronouns, auxiliaries and the most common child-answer verbs.
# Everything else in an English utterance is treated as topic-bearing content.
_TOPIC_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "am",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "because",
        "but",
        "by",
        "can",
        "come",
        "could",
        "d",
        "did",
        "do",
        "does",
        "don",
        "for",
        "from",
        "get",
        "go",
        "got",
        "has",
        "have",
        "he",
        "her",
        "here",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "in",
        "is",
        "it",
        "its",
        "just",
        "know",
        "let",
        "like",
        "likes",
        "ll",
        "look",
        "m",
        "me",
        "my",
        "no",
        "not",
        "now",
        "of",
        "ok",
        "okay",
        "on",
        "or",
        "our",
        "please",
        "re",
        "s",
        "said",
        "say",
        "says",
        "see",
        "she",
        "should",
        "so",
        "t",
        "than",
        "thank",
        "thanks",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "too",
        "up",
        "ve",
        "very",
        "want",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "yes",
        "you",
        "your",
    }
)


@dataclass(frozen=True)
class Activity:
    """One cold-start activity from the pool."""

    id: str
    topic: str


@dataclass(frozen=True)
class ActivityPool:
    """The ordered, data-driven list of cold-start activities."""

    activities: tuple[Activity, ...]

    def next_after(self, activity_id: str | None) -> Activity:
        """Return the next activity, rotating deterministically.

        ``None`` (or an id no longer in the pool) starts at the first activity.
        With one activity the same one is returned, but with the shipped pool
        consecutive calls never repeat.
        """
        if activity_id is None:
            return self.activities[0]
        ids = [activity.id for activity in self.activities]
        try:
            index = ids.index(activity_id)
        except ValueError:
            return self.activities[0]
        return self.activities[(index + 1) % len(self.activities)]


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _parse(raw: Any) -> ActivityPool:
    if not isinstance(raw, dict):
        raise ValueError("activity pool data must be a JSON object")
    raw_activities = raw.get("activities")
    if not isinstance(raw_activities, list) or not raw_activities:
        raise ValueError("activity pool data must contain a non-empty activities list")

    activities: list[Activity] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_activities):
        if not isinstance(item, dict):
            raise ValueError(f"activities[{index}] must be an object")
        activity = Activity(
            id=_require_text(item.get("id"), f"activities[{index}].id"),
            topic=_require_text(item.get("topic"), f"activities[{index}].topic"),
        )
        if activity.id in seen:
            raise ValueError(f"duplicate activity id {activity.id!r}")
        seen.add(activity.id)
        activities.append(activity)
    return ActivityPool(activities=tuple(activities))


def load_activity_pool(path: str | Path | None = None) -> ActivityPool:
    """Load the pool from ``path`` or from this package's bundled JSON."""
    if path is None:
        text = resources.files(DATA_PACKAGE).joinpath(DATA_FILE).read_text(
            encoding="utf-8"
        )
    else:
        text = Path(path).read_text(encoding="utf-8")

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"activity pool data is not valid JSON: {error}") from error
    return _parse(raw)


def detect_topic(transcript: str) -> str | None:
    """Extract the child's topic from one utterance, or ``None``.

    Only English content words count: pronouns, articles, auxiliaries and
    common answer verbs are skipped. The last content word is the head of a
    simple English phrase ("I like cars" -> ``cars``, "my dog" -> ``dog``).
    Chinese turns and pure fillers ("yes", "ok") leave the topic unchanged.
    """
    content = [
        word.casefold()
        for word in _WORD_RE.findall(transcript)
        if word.casefold() not in _TOPIC_STOPWORDS
    ]
    return content[-1] if content else None


class TopicEngine:
    """Stateful topic following plus cold-start activity rotation."""

    def __init__(
        self,
        pool: ActivityPool | None = None,
        *,
        initial_topic: str = "",
    ) -> None:
        self._pool = pool or load_activity_pool()
        self._topic = initial_topic.strip()
        self._last_activity_id: str | None = None

    @property
    def pool(self) -> ActivityPool:
        return self._pool

    @property
    def topic(self) -> str:
        """The topic hint for the next instruction (empty until cold start)."""
        return self._topic

    def dump_state(self) -> dict[str, object]:
        """Serialize the topic and activity rotation cursor."""
        return {
            "topic": self._topic,
            "last_activity_id": self._last_activity_id,
        }

    def load_state(self, data: Mapping[str, Any]) -> None:
        """Restore a snapshot produced by :meth:`dump_state`."""
        self._topic = str(data.get("topic", ""))
        last = data.get("last_activity_id")
        self._last_activity_id = None if last is None else str(last)

    def on_utterance(self, transcript: str) -> str:
        """Follow the child's English topic when one is present."""
        detected = detect_topic(transcript)
        if detected is not None:
            self._topic = detected
        return self._topic

    def cold_start(self) -> str:
        """Choose an activity only when there is no topic at all yet."""
        if not self._topic:
            self._start_activity()
        return self._topic

    def reprompt(self) -> str:
        """Throw a fresh activity, rotating past the one just used."""
        self._start_activity()
        return self._topic

    def _start_activity(self) -> Activity:
        activity = self._pool.next_after(self._last_activity_id)
        self._last_activity_id = activity.id
        self._topic = activity.topic
        return activity
