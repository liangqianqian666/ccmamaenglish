"""Session Memo (specs/0007): parse, warm-up hint, extraction, Usage Record.

Everything runs through the existing seams: the session-context parser, the
``AgentProfile`` seam and the gateway event seam with fake engines.
"""

from __future__ import annotations

import json

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.gateway.session_context import SessionContext
from ccmamaenglish.gateway.usage import UsageTracker
from ccmamaenglish.profiles.base import ChildMemo, ChildProfileInfo, Utterance
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.child_english.memo import (
    extract_session_memo,
    format_memo_hint,
)
from tests.support.fakes import EndRequester, FakeEngine, Speaker


def _agent(profile: ChildEnglishProfile) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=Speaker(),
        request_session_end=EndRequester(),
    )


# --- room metadata parsing ------------------------------------------------


def test_metadata_parses_the_child_memo() -> None:
    raw = json.dumps(
        {
            "child": {
                "profile_id": "child-1",
                "name": "Mia",
                "memo": {
                    "topics": ["dinosaurs"],
                    "words": ["cat", "dog"],
                },
            }
        }
    )

    context = SessionContext.from_metadata(raw)

    assert context.child.memo == ChildMemo(
        topics=("dinosaurs",), words=("cat", "dog")
    )


def test_malformed_memo_fields_degrade_without_raising() -> None:
    raw = json.dumps(
        {
            "child": {
                "name": "Mia",
                "memo": {
                    "topics": ["  ", 3, "x" * 40, "extra topic"],
                    "words": ["a", 4, "", "b", "c", "d", "e", "f"],
                },
            }
        }
    )

    context = SessionContext.from_metadata(raw)

    assert context.child.memo.topics == ("x" * 32,)
    assert context.child.memo.words == ("a", "b", "c", "d", "e")


def test_non_object_memo_is_ignored() -> None:
    raw = json.dumps({"child": {"name": "Mia", "memo": "remember me"}})

    context = SessionContext.from_metadata(raw)

    assert context.child.memo.is_empty


# --- profile warm-up hint -------------------------------------------------


def _profile_with_memo(memo: ChildMemo) -> ChildEnglishProfile:
    return ChildEnglishProfile(
        initial_level_override=2,
        child_profile=ChildProfileInfo(
            profile_id="child-1", name="Mia", age=5, memo=memo
        ),
    )


def test_memo_is_a_soft_hint_in_the_warmup_prompt() -> None:
    profile = _profile_with_memo(
        ChildMemo(topics=("dinosaurs",), words=("cat", "dog"))
    )

    instruction = profile.on_session_start()

    prompt = instruction.system_prompt
    assert "vaguely remember" in prompt
    assert "dinosaurs" in prompt
    assert "cat, dog" in prompt
    assert "never treat it as a fact" in prompt


def test_memo_does_not_change_level_mode_or_guard_mode() -> None:
    plain = _profile_with_memo(ChildMemo())
    with_memo = _profile_with_memo(ChildMemo(topics=("dinosaurs",)))

    plain_start = plain.on_session_start()
    memo_start = with_memo.on_session_start()

    assert memo_start.level == plain_start.level
    assert memo_start.mode == plain_start.mode
    assert memo_start.guard_mode == plain_start.guard_mode
    assert memo_start.voice == plain_start.voice
    assert memo_start.proactive_text == plain_start.proactive_text


def test_no_memo_keeps_the_prompt_unchanged() -> None:
    plain = _profile_with_memo(ChildMemo())
    without_memo = ChildEnglishProfile(
        initial_level_override=2,
        child_profile=ChildProfileInfo(
            profile_id="child-1", name="Mia", age=5
        ),
    )

    assert (
        plain.on_session_start().system_prompt
        == without_memo.on_session_start().system_prompt
    )


def test_memo_hint_stops_after_warmup() -> None:
    profile = _profile_with_memo(ChildMemo(topics=("dinosaurs",)))
    profile.on_session_start()
    for index in range(3):
        profile.on_utterance(
            Utterance("I like it.", 0.9, 1.0 + index * 2, 2.0 + index * 2)
        )

    conversation = profile.on_turn_end()

    assert "vaguely remember" not in conversation.system_prompt


def test_memo_never_overrides_a_new_child_topic() -> None:
    profile = _profile_with_memo(ChildMemo(topics=("dinosaurs",)))
    profile.on_session_start()
    profile.on_utterance(Utterance("I like trains.", 0.9, 1.0, 2.0))

    instruction = profile.on_turn_end()

    assert instruction.topic_hint == "trains"


# --- extraction -----------------------------------------------------------


def test_extract_session_memo_keeps_one_topic_and_five_unique_words() -> None:
    memo = extract_session_memo(
        child_topic="dinosaurs",
        fluent_transcripts=[
            "I like dinosaurs and cat",
            "Cat dog bird fish tree sun",
        ],
    )

    assert memo == {
        "topics": ["dinosaurs"],
        "words": ["i", "like", "dinosaurs", "and", "cat"],
    }


def test_extract_session_memo_is_empty_without_topic_or_words() -> None:
    assert extract_session_memo(
        child_topic=None, fluent_transcripts=[]
    ) == {"topics": [], "words": []}


def test_extract_session_memo_truncates_long_items() -> None:
    memo = extract_session_memo(
        child_topic="  " + "x" * 40, fluent_transcripts=[]
    )

    assert memo["topics"] == ["x" * 32]


def test_format_memo_hint_is_empty_for_an_empty_memo() -> None:
    assert format_memo_hint(ChildMemo()) == ""
    assert "dinosaurs" in format_memo_hint(ChildMemo(topics=("dinosaurs",)))


def test_profile_extracts_only_fluent_turns_and_child_topic() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()
    profile.on_utterance(Utterance("I like dinosaurs.", 0.9, 1.0, 2.0))
    profile.on_turn_end()
    profile.on_utterance(Utterance("我喜欢恐龙", 0.9, 3.0, 4.0))
    profile.on_turn_end()

    memo = profile.build_session_memo()

    assert memo["topics"] == ["dinosaurs"]
    assert "dinosaurs" in memo["words"]
    assert "喜欢" not in " ".join(memo["words"])


def test_profile_with_no_child_topic_does_not_remember_the_seed_theme() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    profile.on_session_start()

    memo = profile.build_session_memo()

    assert memo == {"topics": [], "words": []}


# --- Usage Record ---------------------------------------------------------


def test_usage_record_carries_the_session_memo() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, session_id="sess-1", clock=lambda: 50.0
    )
    profile.on_utterance(Utterance("I like dinosaurs.", 0.9, 1.0, 2.0))
    profile.on_turn_end()
    agent = _agent(profile)

    agent.end_profile_session()
    record = agent.build_usage_record()

    assert record["session_memo"] == {
        "topics": ["dinosaurs"],
        "words": ["i", "like", "dinosaurs"],
    }


def test_usage_record_omits_an_empty_session_memo() -> None:
    profile = ChildEnglishProfile(
        initial_level_override=2, session_id="local-session", clock=lambda: 50.0
    )
    agent = _agent(profile)

    agent.end_profile_session()
    record = agent.build_usage_record()

    assert "session_memo" not in record


def test_usage_tracker_enforces_memo_limits() -> None:
    tracker = UsageTracker(
        context=SessionContext(), started_at=0.0, session_id="sess-1"
    )

    tracker.record_session_memo(
        topics=["a", "b"], words=["w1", "w2", "w3", "w4", "w5", "w6"]
    )

    assert tracker.build()["session_memo"] == {
        "topics": ["a"],
        "words": ["w1", "w2", "w3", "w4", "w5"],
    }
