"""Release version stays consistent between pyproject.toml and the package."""

from __future__ import annotations

import re
from pathlib import Path

import ccmamaenglish


def test_package_version_matches_pyproject() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"$', text, flags=re.MULTILINE)

    assert match is not None, "pyproject.toml has no [project] version"
    assert ccmamaenglish.__version__ == match.group(1)
