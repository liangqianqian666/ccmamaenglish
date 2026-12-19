"""Environment configuration.

Ticket 01 only needs credentials to be loaded and validated loudly. Product
configuration (levels, prompts, voice maps) belongs to ``AgentProfile`` and is
not part of this module.
"""

from __future__ import annotations

import os
import ssl
from pathlib import Path

import aiohttp
import certifi
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]

LIVEKIT_VARS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
DASHSCOPE_VARS = ("DASHSCOPE_API_KEY",)

#: Neutral home for CC Mama's default TTS voice (龙星 longxing_v3).
#:
#: The profile owns the selectable voice catalog and the per-level speed map;
#: this constant is the single default voice identity used by the profile,
#: ``EchoProfile`` and ``verify tts``. ``TTS_VOICE`` overrides it without
#: importing a concrete profile module.
DEFAULT_TTS_VOICE_ID = "longxing_v3"
TTS_VOICE_ENV = "TTS_VOICE"


class MissingEnvError(RuntimeError):
    """Raised when required environment variables are absent."""

    def __init__(self, missing: tuple[str, ...]) -> None:
        self.missing = missing
        super().__init__(
            "missing environment variables: "
            + ", ".join(missing)
            + " (copy .env.example to .env and fill them in)"
        )


def load_env_file(path: Path | None = None) -> None:
    """Load ``.env`` from the project root (or an explicit path)."""
    load_dotenv(dotenv_path=path or PROJECT_ROOT / ".env")


def require_env(*names: str, env_file: Path | None = None) -> dict[str, str]:
    """Return the requested variables, or raise listing every missing one."""
    load_env_file(env_file)
    missing = tuple(name for name in names if not os.environ.get(name))
    if missing:
        raise MissingEnvError(missing)
    return {name: os.environ[name] for name in names}


def env_value(name: str, default: str) -> str:
    """Read an optional variable, falling back to ``default`` when unset/empty."""
    return os.environ.get(name) or default


def tts_voice_id() -> str:
    """Return the configured TTS voice id (``TTS_VOICE`` or the neutral default)."""
    return env_value(TTS_VOICE_ENV, DEFAULT_TTS_VOICE_ID)


def ssl_context() -> ssl.SSLContext:
    """TLS context that trusts certifi's CA bundle.

    Framework Python builds on macOS do not expose a system CA store to
    ``ssl.create_default_context()``; aiohttp then fails DashScope calls with
    CERTIFICATE_VERIFY_FAILED. Every plugin HTTP session must use this context.
    """
    return ssl.create_default_context(cafile=certifi.where())


def new_http_session() -> aiohttp.ClientSession:
    """Create an aiohttp session wired with :func:`ssl_context`."""
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl_context()))
