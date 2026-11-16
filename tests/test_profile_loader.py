"""The loader is the only place that knows a concrete profile import path."""

from __future__ import annotations

import pytest

from ccmamaenglish.profiles.base import AgentProfile
from ccmamaenglish.profiles.loader import ProfileLoadError, load_profile
from ccmamaenglish.profiles.stub import StubProfile


def test_default_spec_loads_the_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_PROFILE", raising=False)

    profile = load_profile()

    assert isinstance(profile, StubProfile)
    assert isinstance(profile, AgentProfile)


def test_agent_profile_env_var_is_honored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PROFILE", "ccmamaenglish.profiles.stub:StubProfile")

    assert isinstance(load_profile(), StubProfile)


def test_explicit_spec_wins_over_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PROFILE", "does.not.exist:Nope")

    profile = load_profile("ccmamaenglish.profiles.stub:StubProfile")

    assert isinstance(profile, StubProfile)


@pytest.mark.parametrize(
    "spec",
    [
        "",
        "no-colon-here",
        ":Missing",
        "ccmamaenglish.profiles.stub:",
        "does.not.exist:Profile",
        "ccmamaenglish.profiles.stub:MissingProfile",
        "tests.test_profile_loader:NotAProfile",
    ],
)
def test_invalid_specs_raise_a_clear_error(spec: str) -> None:
    with pytest.raises(ProfileLoadError):
        load_profile(spec)


class NotAProfile:
    """Intentionally missing the AgentProfile methods."""
