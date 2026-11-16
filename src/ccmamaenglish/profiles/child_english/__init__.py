"""The real child-English profile, composed of focused single-responsibility parts."""

from __future__ import annotations

from .profile import ChildEnglishProfile
from .session_lifecycle import SessionLifecycleConfig

__all__ = ["ChildEnglishProfile", "SessionLifecycleConfig"]
