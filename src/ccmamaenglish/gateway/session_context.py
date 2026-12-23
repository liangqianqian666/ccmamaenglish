"""Session context carried by the LiveKit room metadata.

The cloud token service writes one JSON document into the room metadata::

    {
      "session_id": "…",
      "account_id": "…",
      "device_id": "…",
      "child": {"profile_id": "…", "name": "…", "age": 5,
                "interests": […], "voice_id": "longxing_v3",
                "memo": {"topics": […], "words": […]}},
      "limits": {"session_cap_seconds": 1800, "daily_remaining_seconds": 7200}
    }

No metadata (or unparseable metadata) means local mode: no account, no limits,
environment-variable defaults. Invalid fields are dropped individually so a
bad value never stops a session from starting.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from ..profiles.base import (
    MEMO_MAX_ITEM_CHARS,
    MEMO_MAX_TOPICS,
    MEMO_MAX_WORDS,
    ChildMemo,
    ChildProfileInfo,
)

logger = logging.getLogger(__name__)

#: The Session Cap hard ceiling: 30 minutes per session.
DEFAULT_SESSION_CAP_SECONDS = 1800.0


@dataclass(frozen=True)
class SessionLimits:
    """Server-imposed limits for this session (``None`` = no limit)."""

    session_cap_seconds: float | None = None
    daily_remaining_seconds: float | None = None


@dataclass(frozen=True)
class SessionContext:
    """Account, device, child and limits for one voice session."""

    session_id: str | None = None
    account_id: str | None = None
    device_id: str | None = None
    child: ChildProfileInfo = ChildProfileInfo()
    limits: SessionLimits = SessionLimits()

    @property
    def is_local(self) -> bool:
        """True when no session metadata was present (local open-source mode)."""
        return (
            self.session_id is None
            and self.account_id is None
            and self.device_id is None
            and self.child == ChildProfileInfo()
            and self.limits == SessionLimits()
        )

    @property
    def effective_session_cap_seconds(self) -> float | None:
        """The tightest session cap implied by the limits (``None`` = uncapped).

        ``session_cap_seconds`` is the server-provided cap; a
        ``daily_remaining_seconds`` smaller than it tightens the session so a
        session can never overrun the day's remaining quota.
        """
        caps: list[float] = []
        if self.limits.session_cap_seconds is not None:
            caps.append(self.limits.session_cap_seconds)
        if self.limits.daily_remaining_seconds is not None:
            caps.append(
                min(
                    DEFAULT_SESSION_CAP_SECONDS,
                    self.limits.daily_remaining_seconds,
                )
            )
        return min(caps) if caps else None

    @classmethod
    def from_metadata(cls, raw: str | None) -> SessionContext:
        """Parse room metadata, degrading to local mode on missing/bad input."""
        if raw is None or not raw.strip():
            return cls()
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("ignoring unparseable session metadata")
            return cls()
        if not isinstance(data, dict):
            logger.warning("ignoring non-object session metadata")
            return cls()
        return cls(
            session_id=_optional_str(data.get("session_id")),
            account_id=_optional_str(data.get("account_id")),
            device_id=_optional_str(data.get("device_id")),
            child=_parse_child(data.get("child")),
            limits=_parse_limits(data.get("limits")),
        )


def _optional_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_child(raw: Any) -> ChildProfileInfo:
    if not isinstance(raw, dict):
        return ChildProfileInfo()
    profile_id = _optional_str(raw.get("profile_id")) or ""
    name = _optional_str(raw.get("name")) or ""
    age = raw.get("age")
    if isinstance(age, bool) or not isinstance(age, int):
        age = None
    interests_raw = raw.get("interests")
    interests: tuple[str, ...] = ()
    if isinstance(interests_raw, list):
        interests = tuple(
            item
            for item in (_optional_str(entry) for entry in interests_raw)
            if item is not None
        )
    return ChildProfileInfo(
        profile_id=profile_id,
        name=name,
        age=age,
        interests=interests,
        voice_id=_optional_str(raw.get("voice_id")) or "",
        memo=_parse_memo(raw.get("memo")),
    )


def _parse_memo(raw: Any) -> ChildMemo:
    """Parse the Session Memo; bad fields degrade to empty, never raise."""
    if not isinstance(raw, dict):
        return ChildMemo()
    return ChildMemo(
        topics=_parse_memo_items(raw.get("topics"), MEMO_MAX_TOPICS),
        words=_parse_memo_items(raw.get("words"), MEMO_MAX_WORDS),
    )


def _parse_memo_items(raw: Any, limit: int) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    items: list[str] = []
    for entry in raw:
        text = _optional_str(entry)
        if text is None:
            continue
        items.append(text[:MEMO_MAX_ITEM_CHARS])
        if len(items) >= limit:
            break
    return tuple(items)


def _optional_positive_seconds(value: Any) -> float | None:
    """Parse a non-negative seconds limit; 0 means "no time left" (capped)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0:
        return None
    return float(value)


def _parse_limits(raw: Any) -> SessionLimits:
    if not isinstance(raw, dict):
        return SessionLimits()
    return SessionLimits(
        session_cap_seconds=_optional_positive_seconds(
            raw.get("session_cap_seconds")
        ),
        daily_remaining_seconds=_optional_positive_seconds(
            raw.get("daily_remaining_seconds")
        ),
    )
