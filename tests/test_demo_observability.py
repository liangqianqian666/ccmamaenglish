"""The live demo reads state changes from the gateway log.

The 5-minute demo (ticket 13) shows level upgrades, topic following,
scaffolding rungs and barge-ins by watching the profile log. These tests pin the
exact lines the runbook tells Sisi to look for. No audio or network is involved.
"""

from __future__ import annotations

import logging

import pytest

from ccmamaenglish.profiles.base import Utterance
from ccmamaenglish.profiles.child_english import ChildEnglishProfile

LOGGER_NAME = "ccmamaenglish.profiles.child_english.profile"


def _clear_level_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CC_CHILD_AGE", raising=False)
    monkeypatch.delenv("CC_INITIAL_LEVEL_OVERRIDE", raising=False)


def _utterance(text: str, start: float, end: float) -> Utterance:
    return Utterance(transcript=text, confidence=0.9, start=start, end=end)


def test_session_start_and_topic_following_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(initial_level_override=2)

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        profile.on_session_start()
        profile.on_utterance(_utterance("I like dinosaurs.", 1.0, 2.0))
        profile.on_turn_end()

    messages = [record.getMessage() for record in caplog.records]
    assert any("session start: level=2" in message for message in messages)
    assert any(
        "child topic" in message and "dinosaurs" in message
        for message in messages
    )


def test_parent_adjust_scaffold_and_barge_in_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        profile.on_utterance(_utterance("I like dinosaurs.", 1.0, 2.0))
        profile.on_turn_end()
        profile.on_utterance(_utterance("I see a cat.", 3.0, 4.0))
        profile.on_turn_end()
        profile.on_parent_level_adjust(1)
        profile.on_utterance(_utterance("我不知道。", 5.0, 6.0))
        profile.on_turn_end()
        profile.on_barge_in()

    messages = [record.getMessage() for record in caplog.records]
    assert any("level parent_adjust: 2 -> 3" in message for message in messages)
    assert any("scaffold step 1" in message for message in messages)
    assert any("barge-in observed" in message for message in messages)


def test_proactive_silence_speech_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _clear_level_env(monkeypatch)
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        profile.on_silence(3.0)
        profile.on_silence(30.0)

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "silence 3.0s" in message and "end_session=False" in message
        for message in messages
    )
    assert any(
        "silence 30.0s" in message and "end_session=False" in message
        for message in messages
    )
