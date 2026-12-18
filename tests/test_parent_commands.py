"""Parent Panel commands at the AgentProfile seam (ADR-0004, ADR-0005).

Everything is audio-free and network-free: the profile is driven directly and
through the fake gateway event source.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from ccmamaenglish.profiles.base import (
    AgentProfile,
    ParentCommandAware,
    Utterance,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.stub import StubProfile

SESSION_START = 1_700_000_000.0


class FixedClock:
    """A clock that returns queued times, repeating the last one."""

    def __init__(self, *times: float) -> None:
        self._times = list(times)

    def __call__(self) -> float:
        if len(self._times) > 1:
            return self._times.pop(0)
        return self._times[0]


def _profile(level: int = 2) -> ChildEnglishProfile:
    profile = ChildEnglishProfile(
        initial_level_override=level, clock=FixedClock(SESSION_START)
    )
    profile.on_session_start()
    return profile


def test_child_english_profile_is_parent_command_aware_and_stub_is_not() -> None:
    profile = ChildEnglishProfile(initial_level_override=2)
    stub = StubProfile()

    assert isinstance(profile, AgentProfile)
    assert isinstance(profile, ParentCommandAware)
    assert isinstance(stub, AgentProfile)
    assert not isinstance(stub, ParentCommandAware)


def test_parent_level_up_returns_a_instruction_at_the_new_level() -> None:
    profile = _profile(level=2)

    instruction = profile.on_parent_level_adjust(1)

    assert profile.level == 3
    assert instruction.level == 3
    assert "Level 3" in instruction.system_prompt
    event = profile.level_changes[-1]
    assert (event.from_level, event.to_level) == (2, 3)
    assert event.reason == "parent_adjust"
    assert event.at == SESSION_START


def test_parent_level_down_lowers_one_level() -> None:
    profile = _profile(level=3)

    instruction = profile.on_parent_level_adjust(-1)

    assert profile.level == 2
    assert instruction.level == 2
    assert "Level 2" in instruction.system_prompt
    event = profile.level_changes[-1]
    assert (event.from_level, event.to_level) == (3, 2)
    assert event.reason == "parent_adjust"


def test_parent_level_down_is_floored_at_level_one_without_a_no_op_event() -> None:
    profile = _profile(level=1)

    instruction = profile.on_parent_level_adjust(-1)

    assert profile.level == 1
    assert instruction.level == 1
    assert profile.level_changes == ()


def test_parent_level_up_is_capped_at_level_five_without_a_no_op_event() -> None:
    profile = _profile(level=5)

    instruction = profile.on_parent_level_adjust(1)

    assert profile.level == 5
    assert instruction.level == 5
    assert profile.level_changes == ()


def test_zero_delta_is_a_no_op() -> None:
    profile = _profile(level=3)

    instruction = profile.on_parent_level_adjust(0)

    assert profile.level == 3
    assert instruction.level == 3
    assert profile.level_changes == ()


@pytest.mark.parametrize("delta", ["1", 1.0, True, None])
def test_invalid_parent_delta_is_rejected(delta: object) -> None:
    profile = _profile(level=2)

    with pytest.raises(TypeError):
        profile.on_parent_level_adjust(delta)  # type: ignore[arg-type]


def test_fluent_turns_do_not_undo_a_parent_downgrade() -> None:
    profile = _profile(level=3)

    profile.on_parent_level_adjust(-1)
    for index in range(4):
        profile.on_utterance(
            Utterance(
                "I see a cat.", confidence=0.9, start=1.0 + index, end=2.0 + index
            )
        )
        profile.on_turn_end()

    assert profile.level == 2


def test_parent_level_adjust_is_reported_as_a_level_change_event() -> None:
    profile = _profile(level=2)

    profile.on_parent_level_adjust(1)
    report = profile.build_parent_report()

    assert report["session"]["initial_level"] == 2
    assert report["session"]["final_level"] == 3
    events = report["level_change_events"]
    assert len(events) == 1
    assert set(events[0]) == {"at", "from", "to", "reason"}
    assert events[0]["from"] == 2
    assert events[0]["to"] == 3
    assert events[0]["reason"] == "parent_adjust"
    assert datetime.fromisoformat(events[0]["at"]).timestamp() == SESSION_START


def test_parent_exit_returns_a_goodbye_instruction_that_ends_the_session() -> None:
    profile = _profile(level=2)

    instruction = profile.on_parent_exit()

    assert instruction.end_session is True
    assert instruction.proactive_text
    assert "Bye" in instruction.proactive_text or "Goodbye" in instruction.proactive_text
    assert instruction.level == 2


def test_state_round_trip_keeps_the_manual_level_and_events() -> None:
    profile = _profile(level=2)
    profile.on_parent_level_adjust(1)

    data = json.loads(json.dumps(profile.dump_state()))
    restored = ChildEnglishProfile.load_state(
        data, clock=FixedClock(SESSION_START)
    )

    assert restored.level == 3
    assert restored.level_changes == profile.level_changes
