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

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..._util import CONTRACTION_WORD_RE, load_file_json, load_package_json

DATA_PACKAGE = "ccmamaenglish.profiles.child_english"
DATA_FILE = "data/activities.json"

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
        "afternoon",
        "because",
        "but",
        "by",
        "bye",
        "can",
        "come",
        "could",
        "d",
        "did",
        "do",
        "does",
        "don",
        "evening",
        "fine",
        "for",
        "from",
        "get",
        "go",
        "good",
        "got",
        "great",
        "hello",
        "hey",
        "hi",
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
        "morning",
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
        # Time words, numbers and filler tokens are not child-chosen topics;
        # letting them through makes the prompt chase ASR noise.
        "about",
        "ah",
        "anything",
        "eight",
        "five",
        "four",
        "hmm",
        "nine",
        "nothing",
        "oh",
        "one",
        "seven",
        "six",
        "something",
        "ten",
        "thing",
        "things",
        "three",
        "today",
        "tomorrow",
        "two",
        "uh",
        "um",
        "yeah",
        "yep",
        "nope",
        "yesterday",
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
        raw = load_package_json(DATA_PACKAGE, DATA_FILE, label="activity pool data")
    else:
        raw = load_file_json(path, label="activity pool data")
    return _parse(raw)


#: Colors, sizes, numbers and time words describe a topic; they never become one.
_DETAIL_STOPWORDS: frozenset[str] = frozenset(
    {
        "big",
        "black",
        "blue",
        "brown",
        "eight",
        "fast",
        "five",
        "four",
        "green",
        "huge",
        "little",
        "long",
        "nine",
        "one",
        "orange",
        "pink",
        "purple",
        "red",
        "seven",
        "short",
        "six",
        "slow",
        "small",
        "tall",
        "ten",
        "three",
        "tiny",
        "today",
        "tomorrow",
        "two",
        "very",
        "white",
        "yellow",
        "yesterday",
    }
)

#: Explicit frames that introduce a topic. ``first`` takes the first content
#: word after the frame ("my dinosaur is red" -> dinosaur); ``last`` takes the
#: last ("I like red cars" -> cars).
_TOPIC_FRAMES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("let's", "talk", "about"), "last"),
    (("let", "us", "talk", "about"), "last"),
    (("i", "want", "to", "talk", "about"), "last"),
    (("i", "wanna", "talk", "about"), "last"),
    (("i", "like"), "last"),
    (("i", "have", "a"), "first"),
    (("i", "have"), "first"),
    (("i", "see", "a"), "first"),
    (("i", "see"), "first"),
    (("this", "is", "a"), "first"),
    (("it", "is", "a"), "first"),
    (("there", "is", "a"), "first"),
    (("my",), "first"),
)


def _tokens(transcript: str) -> list[str]:
    return CONTRACTION_WORD_RE.findall(transcript.casefold())


def _after_phrase(words: list[str], phrase: tuple[str, ...]) -> list[str] | None:
    width = len(phrase)
    for index in range(len(words) - width + 1):
        if tuple(words[index : index + width]) == phrase:
            return words[index + width :]
    return None


def _content_after(words: list[str]) -> list[str]:
    return [
        word
        for word in words
        if word not in _TOPIC_STOPWORDS and word not in _DETAIL_STOPWORDS
    ]


def _same_topic(left: str, right: str) -> bool:
    """Treat a simple singular/plural variant as the same child topic."""

    def singular(word: str) -> str:
        if word.endswith("s") and not word.endswith("ss"):
            return word[:-1]
        return word

    return singular(left) == singular(right)


def detect_explicit_topic(transcript: str) -> str | None:
    """Return a topic the child explicitly introduced, or ``None``.

    Only explicit frames ("let's talk about X", "I like X", "my X", "I have a
    X", ...) and a lone content word count. Colors, sizes, numbers and time
    words are details, so "my dinosaur is red" keeps ``dinosaur``. Ambiguous
    turns return ``None``: the LLM's conversation history still follows the
    child, and a missed label is safer than a wrong one.
    """
    words = _tokens(transcript)
    if not words:
        return None

    for phrase, mode in _TOPIC_FRAMES:
        after = _after_phrase(words, phrase)
        if after is None:
            continue
        candidates = _content_after(after)
        if candidates:
            return candidates[0] if mode == "first" else candidates[-1]

    if len(words) == 1 and words[0] not in _TOPIC_STOPWORDS:
        if words[0] not in _DETAIL_STOPWORDS:
            return words[0]
    return None


class TopicEngine:
    """Sticky child topics plus a separate seed-theme rotation."""

    def __init__(
        self,
        pool: ActivityPool | None = None,
        *,
        initial_topic: str = "",
    ) -> None:
        self._pool = pool or load_activity_pool()
        self._child_topic: str | None = None
        self._seed_topic = initial_topic.strip()
        self._last_activity_id: str | None = None

    @property
    def pool(self) -> ActivityPool:
        return self._pool

    @property
    def child_topic(self) -> str | None:
        """The sticky topic the child explicitly introduced, if any."""
        return self._child_topic

    @property
    def seed_topic(self) -> str:
        """The activity-pool theme used only when no Child Topic exists."""
        return self._seed_topic

    @property
    def has_child_topic(self) -> bool:
        return self._child_topic is not None

    @property
    def topic(self) -> str:
        """The current hint: Child Topic first, Seed Theme otherwise."""
        return self._child_topic or self._seed_topic

    def dump_state(self) -> dict[str, object]:
        """Serialize both topic layers and the activity rotation cursor."""
        return {
            "topic": self.topic,
            "child_topic": self._child_topic,
            "seed_topic": self._seed_topic,
            "last_activity_id": self._last_activity_id,
        }

    def load_state(self, data: Mapping[str, Any]) -> None:
        """Restore a snapshot produced by :meth:`dump_state`."""
        child = data.get("child_topic")
        self._child_topic = None if not child else str(child)
        # Older snapshots only had ``topic``; treat it as the seed theme.
        self._seed_topic = str(data.get("seed_topic") or data.get("topic") or "")
        last = data.get("last_activity_id")
        self._last_activity_id = None if last is None else str(last)

    def on_utterance(self, transcript: str) -> str:
        """Update the sticky Child Topic when the child explicitly introduces one."""
        detected = detect_explicit_topic(transcript)
        if detected is not None and (
            self._child_topic is None
            or not _same_topic(self._child_topic, detected)
        ):
            self._child_topic = detected
        return self.topic

    def cold_start(self) -> str:
        """Choose a seed activity only when there is no topic at all yet."""
        if not self._child_topic and not self._seed_topic:
            self._start_seed_activity()
        return self.topic

    def reprompt(self) -> str:
        """Re-engage within a Child Topic, or rotate the Seed Theme when none."""
        if self._child_topic:
            return self._child_topic
        self._start_seed_activity()
        return self._seed_topic

    def reset_to_seed(self) -> str:
        """Scaffolding reset: drop the Child Topic and rotate a fresh Seed Theme."""
        self._child_topic = None
        self._start_seed_activity()
        return self._seed_topic

    def _start_seed_activity(self) -> Activity:
        activity = self._pool.next_after(self._last_activity_id)
        self._last_activity_id = activity.id
        self._seed_topic = activity.topic
        return activity
