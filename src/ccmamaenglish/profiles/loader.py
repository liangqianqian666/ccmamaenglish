"""Load an :class:`AgentProfile` from an import string.

The gateway imports :func:`load_profile` and never a concrete profile class.
``AGENT_PROFILE`` uses ``module:attr`` syntax. The product default is the real
child-English profile; override it for seam demos, for example::

    AGENT_PROFILE=ccmamaenglish.profiles.stub:StubProfile

Swapping business logic therefore means changing this variable (or shipping
another module), not editing gateway code.
"""

from __future__ import annotations

import importlib
import inspect
from typing import cast

from ..config import env_value
from .base import AgentProfile, ChildProfileInfo

DEFAULT_PROFILE_SPEC = (
    "ccmamaenglish.profiles.child_english:ChildEnglishProfile"
)


class ProfileLoadError(RuntimeError):
    """Raised when ``AGENT_PROFILE`` cannot produce an AgentProfile."""


def _accepts_child_profile(factory: object) -> bool:
    try:
        signature = inspect.signature(factory)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return "child_profile" in signature.parameters


def load_profile(
    spec: str | None = None,
    *,
    child: ChildProfileInfo | None = None,
) -> AgentProfile:
    """Instantiate the profile named by ``spec`` or ``$AGENT_PROFILE``.

    When session metadata supplies a ``child``, factories that accept a
    ``child_profile`` keyword receive it; other profiles are constructed as
    before. The keyword is probed with ``inspect.signature``: this is the
    documented optional-constructor seam (instance capabilities use the
    runtime-checkable Protocols in ``profiles.base``).
    """
    resolved = (
        spec
        if spec is not None
        else env_value("AGENT_PROFILE", DEFAULT_PROFILE_SPEC)
    )
    module_name, separator, attr_name = resolved.partition(":")
    if not separator or not module_name or not attr_name:
        raise ProfileLoadError(
            f"AGENT_PROFILE must look like 'module:attr', got {resolved!r}"
        )

    try:
        module = importlib.import_module(module_name)
    except ImportError as error:
        raise ProfileLoadError(
            f"cannot import profile module {module_name!r}: {error}"
        ) from error

    try:
        factory = getattr(module, attr_name)
    except AttributeError as error:
        raise ProfileLoadError(
            f"module {module_name!r} has no attribute {attr_name!r}"
        ) from error

    try:
        if child is not None and _accepts_child_profile(factory):
            profile = factory(child_profile=child)
        else:
            profile = factory()
    except Exception as error:  # noqa: BLE001 - surface the real construction error
        raise ProfileLoadError(
            f"failed to construct {resolved!r}: {type(error).__name__}: {error}"
        ) from error

    if not isinstance(profile, AgentProfile):
        raise ProfileLoadError(
            f"{resolved!r} did not produce an AgentProfile (missing seam methods)"
        )
    return cast(AgentProfile, profile)
