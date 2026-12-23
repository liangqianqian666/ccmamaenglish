"""Local-only dirs (``../ccmamaenglish-scratch``, ``../ccmamaenglish-demo-evidence``)
move with the workspace; docs and tools must anchor to the repo root, never $HOME.
"""

from __future__ import annotations

import re
from pathlib import Path

from tools.demo_evidence import DEFAULT_EVIDENCE_DIR, _main_checkout_root

ROOT = Path(__file__).resolve().parents[1]
HOME_ANCHOR_RE = re.compile(r"\$HOME/|~/|Path\.home\(\)")
# External user dirs that legitimately live outside the workspace.
ALLOWED = re.compile(r"~/Downloads/")


def _violations(path: Path) -> list[str]:
    hits = []
    text = path.read_text(encoding="utf-8")
    for lineno, line in enumerate(text.splitlines(), 1):
        if HOME_ANCHOR_RE.search(ALLOWED.sub("", line)):
            hits.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    return hits


def test_docs_and_tools_anchor_paths_to_repo_root() -> None:
    files = [
        *sorted((ROOT / "docs").rglob("*.md")),
        *sorted((ROOT / "tools").rglob("*.py")),
    ]
    violations = [hit for path in files for hit in _violations(path)]
    assert not violations, (
        "anchor local paths to the repo root (e.g. ../ccmamaenglish-demo-evidence) "
        "instead of $HOME / Path.home():\n" + "\n".join(violations)
    )


def test_default_evidence_dir_is_main_checkout_sibling() -> None:
    assert _main_checkout_root().name == "ccmamaenglish"
    assert DEFAULT_EVIDENCE_DIR == _main_checkout_root().parent / "ccmamaenglish-demo-evidence"
    assert ROOT not in DEFAULT_EVIDENCE_DIR.parents
