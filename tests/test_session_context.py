"""Session context carried by LiveKit room metadata.

The gateway reads the session context from room metadata and builds the
per-session Child Profile from it. Local mode (no metadata) keeps the existing
environment-variable defaults. Everything here is driven through the public
context parser, the profile loader and the gateway event seam.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from ccmamaenglish.gateway.main import GatewayAgent, TtsEngineCache
from ccmamaenglish.gateway.session_context import SessionContext, SessionLimits
from ccmamaenglish.profiles.base import ChildProfileInfo
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.loader import load_profile
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import FakeEngine


def _metadata(**overrides: object) -> str:
    payload: dict[str, object] = {
        "session_id": "sess-1",
        "account_id": "acct-1",
        "device_id": "device-1",
        "child": {
            "profile_id": "child-1",
            "name": "Mia",
            "age": 3,
            "interests": ["恐龙", "画画"],
            "voice_id": "longshanshan_v3",
        },
        "limits": {
            "session_cap_seconds": 1800,
            "daily_remaining_seconds": 7200,
        },
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_metadata_parses_the_child_context_and_limits() -> None:
    context = SessionContext.from_metadata(_metadata())

    assert context.is_local is False
    assert context.session_id == "sess-1"
    assert context.account_id == "acct-1"
    assert context.device_id == "device-1"
    assert context.child == ChildProfileInfo(
        profile_id="child-1",
        name="Mia",
        age=3,
        interests=("恐龙", "画画"),
        voice_id="longshanshan_v3",
    )
    assert context.limits == SessionLimits(
        session_cap_seconds=1800.0,
        daily_remaining_seconds=7200.0,
    )


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_metadata_is_local_mode(raw: str | None) -> None:
    context = SessionContext.from_metadata(raw)

    assert context.is_local is True
    assert context.child == ChildProfileInfo()
    assert context.limits == SessionLimits()


@pytest.mark.parametrize("raw", ["not json", "[]", "123", '"text"'])
def test_malformed_metadata_degrades_to_local_mode(raw: str) -> None:
    context = SessionContext.from_metadata(raw)

    assert context.is_local is True


def test_invalid_fields_degrade_individually_without_raising() -> None:
    raw = json.dumps(
        {
            "session_id": 123,
            "account_id": "",
            "device_id": 7,
            "child": {
                "profile_id": 7,
                "name": 42,
                "age": "5",
                "interests": ["画画", 3, "", " 恐龙 "],
                "voice_id": 42,
            },
            "limits": {
                "session_cap_seconds": -5,
                "daily_remaining_seconds": "soon",
            },
        }
    )

    context = SessionContext.from_metadata(raw)

    assert context.session_id is None
    assert context.account_id is None
    assert context.device_id is None
    assert context.child.profile_id == ""
    assert context.child.name == ""
    assert context.child.age is None
    assert context.child.interests == ("画画", "恐龙")
    assert context.child.voice_id == ""
    assert context.limits == SessionLimits()


def test_age_parsed_as_bool_is_ignored() -> None:
    raw = json.dumps({"child": {"name": "Mia", "age": True}})

    context = SessionContext.from_metadata(raw)

    assert context.child.age is None


def test_named_child_profile_greets_and_addresses_the_child_by_name() -> None:
    profile = ChildEnglishProfile(
        child_profile=ChildProfileInfo(
            profile_id="child-1",
            name="Mia",
            age=3,
            interests=("恐龙",),
        )
    )

    instruction = profile.on_session_start()

    assert instruction.proactive_text.startswith("Hi")
    assert "Mia" in instruction.proactive_text
    assert "Mia" in instruction.system_prompt
    assert profile.level == 1  # age 3 -> level 1
    assert profile.child_id == "child-1"


def test_local_profile_keeps_the_existing_greeting_and_prompt() -> None:
    profile = ChildEnglishProfile(initial_level_override=1)

    instruction = profile.on_session_start()

    assert instruction.proactive_text == "Hi! How are you?"
    assert "name" not in instruction.system_prompt.casefold()


def test_loader_passes_the_session_child_context_to_the_profile() -> None:
    child = ChildProfileInfo(profile_id="child-9", name="Mia", age=5)

    profile = load_profile(child=child)

    assert isinstance(profile, ChildEnglishProfile)
    assert profile.child_id == "child-9"
    assert profile.level == 2  # age 5 -> level 2
    assert "Mia" in profile.on_session_start().proactive_text


def test_loader_ignores_child_context_for_profiles_without_the_hook() -> None:
    child = ChildProfileInfo(profile_id="child-9", name="Mia", age=5)

    profile = load_profile("ccmamaenglish.profiles.stub:StubProfile", child=child)

    assert isinstance(profile, StubProfile)


def test_gateway_uses_the_session_voice_selected_by_the_parent() -> None:
    context = SessionContext.from_metadata(_metadata())
    profile = load_profile(child=context.child)

    agent = GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
    )

    assert agent.tts.voice.voice_id == "longshanshan_v3"


def test_gateway_falls_back_to_the_default_for_an_unknown_voice() -> None:
    raw = json.dumps(
        {"child": {"name": "Mia", "age": 5, "voice_id": "not-a-voice"}}
    )
    context = SessionContext.from_metadata(raw)
    profile = load_profile(child=context.child)

    assert profile.on_session_start().voice.voice_id == "longxing_v3"


def test_unsupported_child_age_from_context_falls_back_instead_of_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CC_CHILD_AGE", raising=False)
    profile = ChildEnglishProfile(
        child_profile=ChildProfileInfo(name="Mia", age=9)
    )

    assert profile.level == 2  # default age 5 -> level 2
    assert "Mia" in profile.on_session_start().proactive_text


def test_gateway_speaks_the_named_greeting_at_session_enter() -> None:
    context = SessionContext.from_metadata(_metadata())
    profile = load_profile(child=context.child)
    spoken: list[str] = []

    async def speaker(text: str) -> None:
        spoken.append(text)

    agent = GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=speaker,
    )

    asyncio.run(agent.on_enter())

    assert len(spoken) == 1
    assert "Mia" in spoken[0]


def test_effective_session_cap_takes_the_tightest_limit() -> None:
    both = SessionContext.from_metadata(
        _metadata(
            limits={
                "session_cap_seconds": 1800,
                "daily_remaining_seconds": 600,
            }
        )
    )
    assert both.effective_session_cap_seconds == 600.0

    daily_only = SessionContext.from_metadata(
        _metadata(limits={"daily_remaining_seconds": 900})
    )
    assert daily_only.effective_session_cap_seconds == 900.0

    daily_above_cap = SessionContext.from_metadata(
        _metadata(limits={"daily_remaining_seconds": 5000})
    )
    assert daily_above_cap.effective_session_cap_seconds == 1800.0

    session_only = SessionContext.from_metadata(
        _metadata(limits={"session_cap_seconds": 1200})
    )
    assert session_only.effective_session_cap_seconds == 1200.0

    assert SessionContext().effective_session_cap_seconds is None


def test_zero_limits_mean_immediately_capped_not_unlimited() -> None:
    context = SessionContext.from_metadata(
        json.dumps(
            {
                "limits": {
                    "session_cap_seconds": 1800,
                    "daily_remaining_seconds": 0,
                }
            }
        )
    )

    assert context.limits.daily_remaining_seconds == 0.0
    assert context.effective_session_cap_seconds == 0.0
