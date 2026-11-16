"""Gateway wiring for the parent report: reply text, TTFT, and persistence.

No audio, network or real LiveKit session is involved: the synchronous
``conversation_item_added`` handler is called directly and the report is read
back from a temporary directory.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from livekit.agents import llm
from livekit.agents.voice import ConversationItemAddedEvent

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.gateway.metrics import TurnLatencyCollector
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import FakeEngine


def _agent(
    profile: Any,
    *,
    latency_collector: TurnLatencyCollector | None = None,
) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        latency_collector=latency_collector,
    )


def _user_item(text: str = "cat") -> llm.ChatMessage:
    return llm.ChatMessage(
        role="user",
        content=[text],
        metrics={"transcription_delay": 0.1},
    )


def _assistant_item(
    text: str = "A cat!", *, e2e_latency: float | None = 0.42
) -> llm.ChatMessage:
    metrics = {} if e2e_latency is None else {"e2e_latency": e2e_latency}
    return llm.ChatMessage(role="assistant", content=[text], metrics=metrics)


def test_assistant_chat_item_feeds_reply_text_and_ttft_to_the_profile() -> None:
    profile = StubProfile()
    agent = _agent(profile, latency_collector=TurnLatencyCollector())

    agent.on_conversation_item(ConversationItemAddedEvent(item=_user_item()))
    agent.on_conversation_item(
        ConversationItemAddedEvent(item=_assistant_item(e2e_latency=0.42))
    )

    assert profile.assistant_texts == ["A cat!"]
    assert profile.response_latencies == [pytest.approx(420.0)]


def test_assistant_item_without_ttft_records_text_but_no_latency() -> None:
    profile = StubProfile()
    agent = _agent(profile, latency_collector=TurnLatencyCollector())

    agent.on_conversation_item(
        ConversationItemAddedEvent(
            item=_assistant_item("Hello!", e2e_latency=None)
        )
    )

    assert profile.assistant_texts == ["Hello!"]
    assert profile.response_latencies == []


def test_user_items_and_non_chat_items_never_become_assistant_text() -> None:
    profile = StubProfile()
    agent = _agent(profile, latency_collector=TurnLatencyCollector())

    agent.on_conversation_item(ConversationItemAddedEvent(item=_user_item()))
    # Bypass validation to prove the handler guards non-ChatMessage items.
    event = ConversationItemAddedEvent.model_construct(item="not a chat message")
    agent.on_conversation_item(event)

    assert profile.assistant_texts == []


def test_empty_assistant_text_is_not_forwarded() -> None:
    profile = StubProfile()
    agent = _agent(profile, latency_collector=TurnLatencyCollector())

    agent.on_conversation_item(
        ConversationItemAddedEvent(item=_assistant_item("   "))
    )

    assert profile.assistant_texts == []


def test_child_report_pairs_the_gateway_reply_and_average_ttft() -> None:
    profile = ChildEnglishProfile(initial_level_override=2, clock=lambda: 100.0)
    agent = _agent(profile, latency_collector=TurnLatencyCollector())

    message = llm.ChatMessage(role="user", content=["I see a cat."])
    asyncio.run(agent.on_user_turn_completed(llm.ChatContext.empty(), message))
    agent.on_conversation_item(
        ConversationItemAddedEvent(item=_assistant_item(e2e_latency=0.5))
    )
    agent.on_conversation_item(
        ConversationItemAddedEvent(item=_assistant_item(e2e_latency=0.7))
    )

    report = profile.build_parent_report()

    # Only the first assistant reply after the turn is paired; the extra
    # assistant message must not be appended to the child turn.
    assert report["turns"][0]["ai_text"] == "A cat!"
    assert report["metrics"]["avg_response_latency_ms"] == 600


def _report_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("parent-report-*.json"))


def test_end_session_persists_the_report_when_configured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CC_REPORT_DIR", str(tmp_path))
    monkeypatch.delenv("CC_REPORT_PATH", raising=False)
    profile = ChildEnglishProfile(clock=lambda: 100.0, session_id="persist-me")
    agent = _agent(profile)

    agent.end_profile_session()

    files = _report_files(tmp_path)
    assert len(files) == 1
    assert files[0].name == "parent-report-persist-me.json"
    report = json.loads(files[0].read_text(encoding="utf-8"))
    assert set(report) == {
        "session",
        "metrics",
        "level_change_events",
        "turns",
        "parent_action",
    }
    assert report["session"]["session_id"] == "persist-me"


def test_end_session_is_log_only_by_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CC_REPORT_DIR", raising=False)
    monkeypatch.delenv("CC_REPORT_PATH", raising=False)
    profile = ChildEnglishProfile(clock=lambda: 100.0)
    agent = _agent(profile)

    report = agent.end_profile_session()

    assert report is not None
    assert list(tmp_path.iterdir()) == []


def test_explicit_report_path_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    explicit = tmp_path / "reports" / "session.json"
    monkeypatch.setenv("CC_REPORT_PATH", str(explicit))
    profile = ChildEnglishProfile(clock=lambda: 100.0)
    agent = _agent(profile)

    agent.end_profile_session()

    assert explicit.exists()
