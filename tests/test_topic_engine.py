"""Child-led topics and the cold-start activity pool, through the seam.

Every test drives ``ChildEnglishProfile`` with ``FakeGatewayEventSource``: no
audio, no network. The topic layer is deliberately independent of the level
layer, so these tests also pin that changing topics never changes the level,
prompt or voice.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.topic_engine import load_activity_pool
from tests.support.event_source import FakeGatewayEventSource

_ENV_VARS = (
    "CC_CHILD_AGE",
    "CC_INITIAL_LEVEL_OVERRIDE",
    "CC_FLUENT_UPGRADE_STREAK",
    "CC_STUCK_SILENCE_STREAK",
    "CC_LONG_SILENCE_SECONDS",
    "CC_LOW_CONFIDENCE_THRESHOLD",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _source(
    **kwargs: object,
) -> tuple[ChildEnglishProfile, FakeGatewayEventSource]:
    kwargs.setdefault("initial_level_override", 2)
    profile = ChildEnglishProfile(**kwargs)  # type: ignore[arg-type]
    return profile, FakeGatewayEventSource(profile)


def test_bundled_pool_contains_the_four_cold_start_activities() -> None:
    pool = load_activity_pool()

    assert [activity.topic for activity in pool.activities] == [
        "fruits and colors",
        "animals and their sounds",
        "counting together",
        "singing and rhythm",
    ]
    assert len({activity.id for activity in pool.activities}) == 4


def test_activity_pool_is_data_driven_from_a_json_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "activities.json"
    path.write_text(
        json.dumps(
            {
                "activities": [
                    {"id": "space", "topic": "outer space"},
                    {"id": "trains", "topic": "trains and tracks"},
                ]
            }
        ),
        encoding="utf-8",
    )

    profile, source = _source(activity_pool=load_activity_pool(path))

    assert source.session_start().topic_hint == "outer space"
    assert profile.level == 2


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-activities"),
        pytest.param({"activities": []}, id="empty-activities"),
        pytest.param({"activities": [{"id": "space"}]}, id="missing-topic"),
        pytest.param(
            {"activities": [{"id": "space", "topic": ""}]}, id="empty-topic"
        ),
        pytest.param(
            {
                "activities": [
                    {"id": "space", "topic": "outer space"},
                    {"id": "space", "topic": "more space"},
                ]
            },
            id="duplicate-id",
        ),
    ],
)
def test_invalid_activity_pool_data_is_rejected(
    tmp_path: Path, payload: dict[str, object]
) -> None:
    path = tmp_path / "activities.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError):
        load_activity_pool(path)


def test_invalid_activity_pool_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "activities.json"
    path.write_text("not json", encoding="utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        load_activity_pool(path)


def test_session_start_opens_with_an_activity_from_the_pool() -> None:
    pool = load_activity_pool()
    _, source = _source()

    instruction = source.session_start()

    assert instruction.topic_hint in {activity.topic for activity in pool.activities}


@pytest.mark.parametrize(
    ("transcript", "expected_topic"),
    [
        ("Dinosaurs!", "dinosaurs"),
        ("I like cars.", "cars"),
        ("my dog", "dog"),
        ("I see a cat.", "cat"),
        ("My dinosaur is red.", "dinosaur"),
        ("I like red cars.", "cars"),
        ("Let's talk about cars.", "cars"),
    ],
)
def test_child_introduced_topic_becomes_the_topic_hint(
    transcript: str, expected_topic: str
) -> None:
    _, source = _source()
    start = source.session_start()

    turn = source.speak(transcript, confidence=0.9, start=1.0, end=2.0)

    assert turn.topic_hint == expected_topic
    # Topic and difficulty are orthogonal: only the hint moved.
    assert turn.level == start.level
    assert turn.voice == start.voice
    assert turn.system_prompt == start.system_prompt


def test_details_do_not_create_or_replace_a_child_topic() -> None:
    _, source = _source()
    start = source.session_start()
    source.speak("Dinosaurs!", confidence=0.9, start=1.0, end=2.0)

    detail_turn = source.speak(
        "I want blue.", confidence=0.9, start=3.0, end=4.0
    )
    color_turn = source.speak(
        "My dinosaur is red.", confidence=0.9, start=5.0, end=6.0
    )

    assert detail_turn.topic_hint == "dinosaurs"
    assert color_turn.topic_hint == "dinosaurs"
    assert color_turn.topic_hint != start.topic_hint


@pytest.mark.parametrize("transcript", ["Two.", "One two three."])
def test_numbers_do_not_become_the_topic(transcript: str) -> None:
    _, source = _source(topic_hint="cars")
    source.session_start()

    turn = source.speak(transcript, confidence=0.9, start=1.0, end=2.0)

    assert turn.topic_hint == "cars"


def test_low_confidence_noise_does_not_hijack_the_topic() -> None:
    _, source = _source(topic_hint="cars")
    source.session_start()

    turn = source.speak(
        "Ich menich and like.", confidence=0.2, start=1.0, end=2.0
    )

    assert turn.topic_hint == "cars"


def test_greetings_do_not_become_the_topic() -> None:
    _, source = _source(topic_hint="cars")
    source.session_start()

    turn = source.speak("Hello! How are you?", confidence=0.9, start=1.0, end=2.0)

    assert turn.topic_hint == "cars"


def test_topics_without_english_content_words_keep_the_current_topic() -> None:
    _, source = _source()
    source.session_start()
    first = source.speak("dinosaurs", confidence=0.9, start=1.0, end=2.0)

    second = source.speak("这是苹果。", confidence=0.9, start=3.0, end=4.0)

    assert first.topic_hint == "dinosaurs"
    assert second.topic_hint == "dinosaurs"


def test_switching_topics_across_turns_never_changes_the_level() -> None:
    _, source = _source(initial_level_override=3)
    start = source.session_start()
    expected_topics = ["dinosaurs", "cars", "dog", "dragons"]

    turns = []
    for index, topic in enumerate(expected_topics):
        start_at = 1.0 + index * 3.0
        turns.append(
            source.speak(
                f"I like {topic}.",
                confidence=0.9,
                start=start_at,
                end=start_at + 1.0,
            )
        )
        # Break the fluent streak so repeated fluent turns cannot upgrade.
        source.silence(3.0)

    assert [turn.topic_hint for turn in turns] == expected_topics
    assert all(turn.level == start.level == 3 for turn in turns)
    assert all(turn.voice == start.voice for turn in turns)
    # Topic changes never touch the level; the conversation stage may still
    # move from warm-up to conversation on schedule, and all live turns are
    # spoken as written.
    assert [turn.guard_mode for turn in turns] == ["off", "off", "off", "off"]


def test_configured_topic_hint_is_kept_at_session_start() -> None:
    _, source = _source(topic_hint="cars")

    assert source.session_start().topic_hint == "cars"


def test_reprompt_returns_a_fresh_activity_for_tickets_09_and_10() -> None:
    pool = load_activity_pool()
    pool_topics = {activity.topic for activity in pool.activities}
    profile, source = _source(initial_level_override=3)
    start = source.session_start()

    prompts = [start.topic_hint]
    for _ in range(len(pool.activities) + 1):
        instruction = profile.reprompt()
        prompts.append(instruction.topic_hint)
        # Re-prompting changes the topic only, never the level layer.
        assert instruction.level == start.level
        assert instruction.system_prompt == start.system_prompt
        assert instruction.voice == start.voice

    assert set(prompts) <= pool_topics
    assert all(
        earlier != later for earlier, later in zip(prompts, prompts[1:])
    )
    # Deterministic rotation cycles through the whole pool.
    assert len(set(prompts)) == len(pool.activities)


def test_reprompt_keeps_a_child_topic_and_does_not_swap_in_a_pool_theme() -> None:
    profile, source = _source()
    source.session_start()
    source.speak("dinosaurs", confidence=0.9, start=1.0, end=2.0)

    instruction = profile.on_silence(90.0)

    assert instruction is not None
    assert instruction.topic_hint == "dinosaurs"
    assert "dinosaurs" in instruction.proactive_text.casefold()


def test_reprompt_uses_a_pool_theme_only_when_no_child_topic_exists() -> None:
    pool = load_activity_pool()
    pool_topics = {activity.topic for activity in pool.activities}
    profile, source = _source()
    source.session_start()

    instruction = profile.on_silence(90.0)

    assert instruction is not None
    assert instruction.topic_hint in pool_topics
