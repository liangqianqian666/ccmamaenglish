"""Small, dependency-free helpers shared across the package.

This module is private (the leading underscore keeps it off the public API).
It exists only to keep environment parsing, package-data loading and the small
validation helpers in one place; behavior and error messages are intentionally
identical to the call sites it replaced.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any, overload

#: One English word: letters only. Shared by vocabulary and topic extraction.
WORD_RE = re.compile(r"[A-Za-z]+")

#: One normalized token; contractions count as a single word. Used by the
#: gateway-side constraint matcher, which normalizes to lowercase first.
CONTRACTION_WORD_RE = re.compile(r"[a-z]+(?:'[a-z]+)?")


# --- Environment parsing --------------------------------------------------


@overload
def env_int(name: str, default: int) -> int: ...


@overload
def env_int(name: str, default: None = None) -> int | None: ...


def env_int(name: str, default: int | None = None) -> int | None:
    """Read an optional integer environment variable.

    ``None`` / an empty value returns ``default``. A non-integer value is a
    configuration error surfaced with the variable name.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def env_float(name: str, default: float) -> float:
    """Read an optional float environment variable, or ``default`` when unset."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def env_positive_float(name: str, default: float) -> float:
    """Read an optional strictly-positive float, or ``default`` when unset."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None
    if value <= 0:
        raise ValueError(f"{name} must be a positive number, got {raw!r}") from None
    return value


# --- Validation ----------------------------------------------------------


def require_positive_int(value: object, field: str) -> int:
    """Validate a strictly-positive int, rejecting ``bool`` explicitly."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int")
    if value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def require_positive_number(value: object, field: str) -> float:
    """Validate a strictly-positive number, rejecting ``bool`` explicitly."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    if value <= 0:
        raise ValueError(f"{field} must be a positive number")
    return float(value)


def positive_int_field(value: object, field: str) -> int:
    """Validate a positive int in package data (ValueError for every failure)."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def positive_number_field(value: object, field: str) -> float:
    """Validate a positive number in package data (ValueError for every failure)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{field} must be a positive number")
    return float(value)


def optional_float(value: object, field: str = "state timestamp") -> float | None:
    """Coerce a JSON timestamp to float, preserving ``None``."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError(f"{field} must be a number")
    return float(value)


def mapping_list(value: object) -> list[Mapping[str, Any]]:
    """Validate a JSON list whose entries are objects."""
    if not isinstance(value, list):
        raise ValueError("state field must be a list")
    if not all(isinstance(item, Mapping) for item in value):
        raise ValueError("state list entries must be objects")
    return value


# --- Package data --------------------------------------------------------


def parse_json(text: str, *, label: str) -> Any:
    """Parse JSON text, turning a decode error into a labelled ``ValueError``."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"{label} is not valid JSON: {error}") from error


def load_package_json(package: str, resource: str, *, label: str) -> Any:
    """Load a JSON file bundled inside ``package``."""
    text = resources.files(package).joinpath(resource).read_text(encoding="utf-8")
    return parse_json(text, label=label)


def load_file_json(path: str | Path, *, label: str) -> Any:
    """Load a JSON file from an explicit filesystem path."""
    text = Path(path).read_text(encoding="utf-8")
    return parse_json(text, label=label)
