"""Durable storage for the structured session report.

Deliberately profile-agnostic: the gateway may persist any report mapping
without importing a concrete business profile. Configuration is opt-in
(``$CC_REPORT_PATH`` or ``$CC_REPORT_DIR``); the default is log-only so a local
run never writes report files into the repository.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path

logger = logging.getLogger(__name__)

REPORT_DIR_ENV = "CC_REPORT_DIR"
REPORT_PATH_ENV = "CC_REPORT_PATH"


def persist_parent_report(
    report: Mapping[str, object],
    *,
    report_path: str | os.PathLike[str] | None = None,
    report_dir: str | os.PathLike[str] | None = None,
) -> str | None:
    """Persist the report when configured, otherwise log it and do nothing.

    Resolution order: explicit ``report_path``, ``$CC_REPORT_PATH``, explicit
    ``report_dir``, ``$CC_REPORT_DIR``. A directory target writes
    ``parent-report-<session_id>.json``. With no target the report is log-only
    and no file is written (the default: never write into the repo).
    """
    session = report.get("session", {})
    session_id = (
        str(session.get("session_id", "unknown"))
        if isinstance(session, Mapping)
        else "unknown"
    )

    target: Path | None = None
    explicit_path = report_path or os.environ.get(REPORT_PATH_ENV, "").strip()
    if explicit_path:
        target = Path(explicit_path)
    else:
        directory = report_dir or os.environ.get(REPORT_DIR_ENV, "").strip()
        if directory:
            target = Path(directory) / f"parent-report-{session_id}.json"

    if target is None:
        logger.info("parent report: %s", report)
        return None

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("parent report written: %s", target)
    return str(target)
