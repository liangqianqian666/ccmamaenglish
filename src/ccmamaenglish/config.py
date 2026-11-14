"""Environment configuration.

Ticket 01 only needs credentials to be loaded and validated loudly. Product
configuration (levels, prompts, voice maps) belongs to ``AgentProfile`` and is
not part of this module.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]

LIVEKIT_VARS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
DASHSCOPE_VARS = ("DASHSCOPE_API_KEY",)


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
