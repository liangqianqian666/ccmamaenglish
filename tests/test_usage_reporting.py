"""Cloud usage reporting seam: no-op by default, signed HTTP when configured.

Everything is exercised with a fake HTTP session and the gateway event seam;
no network or audio is involved.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json

import pytest

from ccmamaenglish.gateway.main import (
    GatewayAgent,
    TtsEngineCache,
    finalize_closed_session,
)
from ccmamaenglish.gateway.session_context import SessionContext
from ccmamaenglish.gateway.usage_report import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    HttpUsageReporter,
    NoopUsageReporter,
    usage_reporter_from_env,
)
from ccmamaenglish.profiles.child_english import ChildEnglishProfile
from ccmamaenglish.profiles.stub import StubProfile
from tests.support.fakes import FakeEngine


class FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class FakeHttpSession:
    def __init__(self, status: int = 202) -> None:
        self.status = status
        self.calls: list[tuple[str, bytes, dict[str, str]]] = []

    def post(self, url: str, *, data: bytes, headers: dict[str, str]):
        self.calls.append((url, data, headers))
        return FakeResponse(self.status)


class RecordingReporter:
    def __init__(self, *, fail: Exception | None = None) -> None:
        self.records: list[dict[str, object]] = []
        self._fail = fail

    async def report(self, record: dict[str, object]) -> None:
        if self._fail is not None:
            raise self._fail
        self.records.append(record)


def _record() -> dict[str, object]:
    return {
        "session_id": "sess-1",
        "account_id": "acct-1",
        "child_profile_id": "child-1",
        "started_at": "2026-12-15T10:00:00+00:00",
        "ended_at": "2026-12-15T10:05:00+00:00",
        "duration_seconds": 300.0,
        "conversation_seconds": 300.0,
        "end_reason": "completed",
        "llm": {"prompt_tokens": 120, "completion_tokens": 45},
        "asr_estimated_seconds": 12.0,
        "tts_estimated_characters": 200,
        "estimated_cost_cny": 0.05,
    }


def test_usage_reporter_from_env_is_noop_when_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CC_CLOUD_USAGE_URL", raising=False)
    monkeypatch.delenv("CC_CLOUD_USAGE_SECRET", raising=False)

    assert isinstance(usage_reporter_from_env(), NoopUsageReporter)


def test_usage_reporter_from_env_builds_http_reporter_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_CLOUD_USAGE_URL", "https://cloud.example/api/usage")
    monkeypatch.setenv("CC_CLOUD_USAGE_SECRET", "s3cr3t")

    assert isinstance(usage_reporter_from_env(), HttpUsageReporter)


def test_usage_reporter_requires_a_secret_to_enable_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_CLOUD_USAGE_URL", "https://cloud.example/api/usage")
    monkeypatch.delenv("CC_CLOUD_USAGE_SECRET", raising=False)

    assert isinstance(usage_reporter_from_env(), NoopUsageReporter)


def test_http_reporter_posts_signed_record_with_timestamp() -> None:
    session = FakeHttpSession()
    reporter = HttpUsageReporter(
        url="https://cloud.example/internal/usage",
        secret="s3cr3t",
        http_session=session,
        clock=lambda: 1700000000.0,
    )
    record = _record()

    asyncio.run(reporter.report(record))

    assert len(session.calls) == 1
    url, body, headers = session.calls[0]
    assert url == "https://cloud.example/internal/usage"
    assert json.loads(body) == record
    assert headers[TIMESTAMP_HEADER] == "1700000000"
    expected = hmac.new(
        b"s3cr3t", b"1700000000." + body, hashlib.sha256
    ).hexdigest()
    assert headers[SIGNATURE_HEADER] == expected


def test_http_reporter_raises_on_error_status() -> None:
    session = FakeHttpSession(status=500)
    reporter = HttpUsageReporter(
        url="https://cloud.example/internal/usage",
        secret="s3cr3t",
        http_session=session,
    )

    with pytest.raises(RuntimeError):
        asyncio.run(reporter.report(_record()))


def test_noop_reporter_accepts_records() -> None:
    asyncio.run(NoopUsageReporter().report(_record()))


def _context() -> SessionContext:
    return SessionContext.from_metadata(
        json.dumps(
            {
                "session_id": "sess-1",
                "account_id": "acct-1",
                "device_id": "device-1",
                "child": {"profile_id": "child-1", "name": "Mia", "age": 5},
                "limits": {"session_cap_seconds": 1800},
            }
        )
    )


def _agent(profile, reporter: RecordingReporter, *, context=None) -> GatewayAgent:
    return GatewayAgent(
        profile=profile,
        instruction=profile.on_session_start(),
        engine_cache=TtsEngineCache(lambda voice: FakeEngine(voice)),
        agent_is_speaking=lambda: False,
        speaker=_noop_speaker,
        request_session_end=_noop_end,
        session_context=context,
        usage_reporter=reporter,
        clock=lambda: 100.0,
    )


async def _noop_speaker(text: str) -> None:
    pass


async def _noop_end() -> None:
    pass


def test_gateway_reports_usage_exactly_once_at_session_end() -> None:
    async def run() -> None:
        reporter = RecordingReporter()
        profile = StubProfile()
        agent = _agent(profile, reporter, context=_context())

        agent.end_profile_session()
        await asyncio.sleep(0)
        agent.end_profile_session()
        await asyncio.sleep(0)

        assert len(reporter.records) == 1
        assert reporter.records[0]["session_id"] == "sess-1"
        assert reporter.records[0]["account_id"] == "acct-1"
        assert reporter.records[0]["device_id"] == "device-1"
        assert reporter.records[0]["end_reason"] == "completed"

    asyncio.run(run())


def test_usage_report_failure_does_not_break_session_end(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        reporter = RecordingReporter(fail=RuntimeError("cloud down"))
        profile = StubProfile()
        agent = _agent(profile, reporter, context=_context())

        agent.end_profile_session()
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert agent.build_usage_record()["session_id"] == "sess-1"

    asyncio.run(run())
    assert "usage report failed" in caplog.text


def test_session_end_without_a_running_loop_does_not_crash() -> None:
    reporter = RecordingReporter()
    profile = ChildEnglishProfile(initial_level_override=2, clock=lambda: 1.0)
    agent = _agent(profile, reporter)

    agent.end_profile_session()

    assert agent.build_usage_record()["end_reason"] == "completed"
    assert reporter.records == []


def test_closed_session_reports_usage_and_requests_job_shutdown() -> None:
    async def run() -> None:
        reporter = RecordingReporter()
        profile = StubProfile()
        agent = _agent(profile, reporter, context=_context())
        shutdown_calls: list[str] = []

        finalize_closed_session(
            agent,
            None,
            request_job_shutdown=lambda: shutdown_calls.append("shutdown"),
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert shutdown_calls == ["shutdown"]
        assert len(reporter.records) == 1
        assert reporter.records[0]["session_id"] == "sess-1"

    asyncio.run(run())


def test_agent_initiated_end_does_not_request_job_shutdown_twice() -> None:
    async def run() -> None:
        reporter = RecordingReporter()
        profile = StubProfile()
        agent = _agent(profile, reporter, context=_context())
        # Simulate the agent's own end path having already started.
        agent._session_ending = True  # noqa: SLF001 - white-box for this guard
        shutdown_calls: list[str] = []

        finalize_closed_session(
            agent,
            None,
            request_job_shutdown=lambda: shutdown_calls.append("shutdown"),
        )
        await asyncio.sleep(0)

        assert shutdown_calls == []
        assert len(reporter.records) == 1

    asyncio.run(run())
