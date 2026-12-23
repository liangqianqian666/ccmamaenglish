"""Per-session Usage Record: real LLM tokens plus estimated ASR/TTS cost.

LLM tokens are real (the Aliyun plugin returns DashScope usage and the
framework aggregates it into ``AgentSessionUsage``). ASR audio seconds and TTS
characters are estimates from data the gateway already has: child speech
timestamps and the text actually sent for synthesis. The estimated cost is
computed from a configurable price table and clearly marked as an estimate.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Final, Literal, TypedDict

from .._util import env_float
from ..profiles.base import MEMO_MAX_TOPICS, MEMO_MAX_WORDS
from .session_context import SessionContext

#: Why a session ended. Shared wire contract with the cloud ingestion
#: endpoint (ccmama-cloud ``VALID_END_REASONS`` validates exactly these five;
#: the private repo adds ``parent_exit`` alongside this change).
EndReason = Literal[
    "completed", "away_goodbye", "session_cap", "parent_exit", "error"
]

END_COMPLETED: Final[EndReason] = "completed"
END_AWAY_GOODBYE: Final[EndReason] = "away_goodbye"
END_SESSION_CAP: Final[EndReason] = "session_cap"
END_PARENT_EXIT: Final[EndReason] = "parent_exit"
END_ERROR: Final[EndReason] = "error"

END_REASONS: tuple[EndReason, ...] = (
    END_COMPLETED,
    END_AWAY_GOODBYE,
    END_SESSION_CAP,
    END_PARENT_EXIT,
    END_ERROR,
)


class LLMUsageRecord(TypedDict):
    prompt_tokens: int
    completion_tokens: int


class SessionMemoRecord(TypedDict):
    topics: list[str]
    words: list[str]


class _UsageRecordRequired(TypedDict):
    session_id: str
    account_id: str
    device_id: str
    child_profile_id: str
    started_at: str
    ended_at: str
    duration_seconds: float
    conversation_seconds: float
    end_reason: EndReason
    llm: LLMUsageRecord
    asr_estimated_seconds: float
    tts_estimated_characters: int
    estimated_cost_cny: float
    wasted_generation_count: int
    wasted_generation_tokens_estimated: int


class UsageRecord(_UsageRecordRequired, total=False):
    """The JSON-serializable per-session Usage Record (see GLOSSARY).

    ``wasted_generation_count`` is the number of preemptive reply generations
    that never landed as a finalized reply (ADR-0010). ``wasted_generation_tokens_estimated``
    estimates their cost as billed LLM completion tokens minus the tokens in
    finalized replies (rough charset estimate, clamped at zero); both are
    best-effort and reported with the rest of the Usage Record once per
    session. ``device_id`` is the client device from room metadata
    (``account_id`` + ``device_id`` identifies the device); empty in local mode.
    ``session_memo`` is the optional Session Memo (specs/0007); the key is
    absent when the session produced nothing worth remembering.
    """

    session_memo: SessionMemoRecord

PRICE_LLM_INPUT_ENV = "CC_PRICE_LLM_INPUT_PER_1K"
PRICE_LLM_OUTPUT_ENV = "CC_PRICE_LLM_OUTPUT_PER_1K"
PRICE_ASR_ENV = "CC_PRICE_ASR_PER_SECOND"
PRICE_TTS_ENV = "CC_PRICE_TTS_PER_CHARACTER"

DEFAULT_LLM_INPUT_PER_1K_CNY = 0.0008
DEFAULT_LLM_OUTPUT_PER_1K_CNY = 0.002
DEFAULT_ASR_PER_SECOND_CNY = 0.00018
DEFAULT_TTS_PER_CHARACTER_CNY = 0.0001


@dataclass(frozen=True)
class PriceTable:
    """Configurable unit prices used only for the cost estimate (CNY)."""

    llm_input_per_1k_tokens_cny: float = DEFAULT_LLM_INPUT_PER_1K_CNY
    llm_output_per_1k_tokens_cny: float = DEFAULT_LLM_OUTPUT_PER_1K_CNY
    asr_per_second_cny: float = DEFAULT_ASR_PER_SECOND_CNY
    tts_per_character_cny: float = DEFAULT_TTS_PER_CHARACTER_CNY

    @classmethod
    def from_env(cls) -> PriceTable:
        return cls(
            llm_input_per_1k_tokens_cny=env_float(
                PRICE_LLM_INPUT_ENV, DEFAULT_LLM_INPUT_PER_1K_CNY
            ),
            llm_output_per_1k_tokens_cny=env_float(
                PRICE_LLM_OUTPUT_ENV, DEFAULT_LLM_OUTPUT_PER_1K_CNY
            ),
            asr_per_second_cny=env_float(
                PRICE_ASR_ENV, DEFAULT_ASR_PER_SECOND_CNY
            ),
            tts_per_character_cny=env_float(
                PRICE_TTS_ENV, DEFAULT_TTS_PER_CHARACTER_CNY
            ),
        )

    def estimate_cost_cny(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        asr_seconds: float,
        tts_characters: int,
    ) -> float:
        """Estimated session cost in CNY (not a bill; an estimate)."""
        cost = (
            prompt_tokens / 1000 * self.llm_input_per_1k_tokens_cny
            + completion_tokens / 1000 * self.llm_output_per_1k_tokens_cny
            + asr_seconds * self.asr_per_second_cny
            + tts_characters * self.tts_per_character_cny
        )
        return round(cost, 6)


def _iso_utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


class UsageTracker:
    """Collects one session's usage and renders the Usage Record."""

    def __init__(
        self,
        *,
        context: SessionContext,
        started_at: float,
        session_id: str = "",
        price_table: PriceTable | None = None,
    ) -> None:
        self._context = context
        self._session_id = context.session_id or session_id
        self._started_at = started_at
        self._price = price_table or PriceTable.from_env()
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._asr_seconds = 0.0
        self._tts_characters = 0
        self._wasted_generation_count = 0
        self._wasted_generation_tokens_estimated = 0
        self._session_memo: SessionMemoRecord | None = None
        self._ended_at: float | None = None
        self._end_reason: EndReason = END_COMPLETED

    def record_llm_tokens(
        self, *, prompt_tokens: int, completion_tokens: int
    ) -> None:
        """Replace the totals with the cumulative LLM usage snapshot."""
        self._prompt_tokens = max(0, int(prompt_tokens))
        self._completion_tokens = max(0, int(completion_tokens))

    def record_child_speech(self, seconds: float) -> None:
        if seconds > 0:
            self._asr_seconds += seconds

    def record_tts_characters(self, count: int) -> None:
        if count > 0:
            self._tts_characters += count

    def record_wasted_generations(
        self, *, count: int, tokens_estimated: int
    ) -> None:
        """Store the latest best-effort preemptive waste snapshot."""
        self._wasted_generation_count = max(0, int(count))
        self._wasted_generation_tokens_estimated = max(
            0, int(tokens_estimated)
        )

    def record_session_memo(
        self, *, topics: Sequence[str], words: Sequence[str]
    ) -> None:
        """Store the Session Memo; empty input means the key is not sent."""
        cleaned_topics = [t for t in topics if t][:MEMO_MAX_TOPICS]
        cleaned_words = [w for w in words if w][:MEMO_MAX_WORDS]
        if not cleaned_topics and not cleaned_words:
            self._session_memo = None
            return
        self._session_memo = {
            "topics": cleaned_topics,
            "words": cleaned_words,
        }

    def mark_ended(self, at: float, reason: EndReason) -> None:
        if self._ended_at is not None:
            return
        self._ended_at = at
        self._end_reason = reason

    def build(self) -> UsageRecord:
        ended_at = self._ended_at if self._ended_at is not None else self._started_at
        duration = max(0.0, ended_at - self._started_at)
        cost = self._price.estimate_cost_cny(
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            asr_seconds=self._asr_seconds,
            tts_characters=self._tts_characters,
        )
        record: UsageRecord = {
            "session_id": self._session_id,
            "account_id": self._context.account_id or "",
            "device_id": self._context.device_id or "",
            "child_profile_id": self._context.child.profile_id,
            "started_at": _iso_utc(self._started_at),
            "ended_at": _iso_utc(ended_at),
            "duration_seconds": round(duration, 1),
            "conversation_seconds": round(duration, 1),
            "end_reason": self._end_reason,
            "llm": {
                "prompt_tokens": self._prompt_tokens,
                "completion_tokens": self._completion_tokens,
            },
            "asr_estimated_seconds": round(self._asr_seconds, 1),
            "tts_estimated_characters": self._tts_characters,
            "estimated_cost_cny": cost,
            "wasted_generation_count": self._wasted_generation_count,
            "wasted_generation_tokens_estimated": (
                self._wasted_generation_tokens_estimated
            ),
        }
        if self._session_memo is not None:
            record["session_memo"] = self._session_memo
        return record


def llm_token_totals(model_usage: Iterable[Any]) -> tuple[int, int]:
    """Sum prompt/completion tokens across the LLM entries of a usage snapshot."""
    prompt = completion = 0
    for entry in model_usage:
        if getattr(entry, "type", None) != "llm_usage":
            continue
        prompt += int(getattr(entry, "input_tokens", 0))
        completion += int(getattr(entry, "output_tokens", 0))
    return prompt, completion
