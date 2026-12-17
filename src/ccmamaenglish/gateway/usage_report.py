"""Cloud usage reporting seam.

The open-source gateway runs with no account backend: the default reporter is
a no-op. Point ``CC_CLOUD_USAGE_URL`` and ``CC_CLOUD_USAGE_SECRET`` at the
private cloud service and each session's Usage Record is POSTed once when the
session ends, signed with HMAC-SHA256 over ``timestamp.body``.

Reporting is best-effort: a failed report is logged and never blocks or breaks
session teardown.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol, runtime_checkable

import aiohttp

from ..config import env_value

logger = logging.getLogger(__name__)

REPORT_URL_ENV = "CC_CLOUD_USAGE_URL"
REPORT_SECRET_ENV = "CC_CLOUD_USAGE_SECRET"
SIGNATURE_HEADER = "X-CC-Signature"
TIMESTAMP_HEADER = "X-CC-Timestamp"


@runtime_checkable
class UsageReporter(Protocol):
    """Sends one Usage Record to the operating backend."""

    async def report(self, record: Mapping[str, object]) -> None: ...


class NoopUsageReporter:
    """Default reporter: local open-source mode sends nothing."""

    async def report(self, record: Mapping[str, object]) -> None:
        return None


def sign_payload(secret: str, timestamp: str, body: bytes) -> str:
    """HMAC-SHA256 hex digest over ``timestamp.body``."""
    message = timestamp.encode("utf-8") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


class HttpUsageReporter:
    """POSTs the Usage Record to the cloud with an HMAC signature header."""

    def __init__(
        self,
        *,
        url: str,
        secret: str,
        http_session: Any | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not url:
            raise ValueError("usage report url must not be empty")
        if not secret:
            raise ValueError("usage report secret must not be empty")
        self._url = url
        self._secret = secret
        self._http_session = http_session
        self._clock = clock

    async def report(self, record: Mapping[str, object]) -> None:
        body = json.dumps(
            record, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        timestamp = str(int(self._clock()))
        headers = {
            "Content-Type": "application/json",
            SIGNATURE_HEADER: sign_payload(self._secret, timestamp, body),
            TIMESTAMP_HEADER: timestamp,
        }
        if self._http_session is not None:
            await self._post(self._http_session, body, headers)
            return
        async with aiohttp.ClientSession() as session:
            await self._post(session, body, headers)

    async def _post(
        self, session: Any, body: bytes, headers: dict[str, str]
    ) -> None:
        async with session.post(
            self._url, data=body, headers=headers
        ) as response:
            if response.status >= 400:
                raise RuntimeError(
                    f"usage report rejected: HTTP {response.status}"
                )


def usage_reporter_from_env() -> UsageReporter:
    """Build the reporter from the environment (no-op unless fully configured)."""
    url = env_value(REPORT_URL_ENV, "")
    secret = env_value(REPORT_SECRET_ENV, "")
    if not url:
        return NoopUsageReporter()
    if not secret:
        logger.warning(
            "%s is set without %s; usage reporting is disabled",
            REPORT_URL_ENV,
            REPORT_SECRET_ENV,
        )
        return NoopUsageReporter()
    return HttpUsageReporter(url=url, secret=secret)
