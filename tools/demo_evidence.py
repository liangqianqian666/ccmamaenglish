#!/usr/bin/env python3
"""SYNTHETIC demo evidence: a deterministic profile session -> parent report.

This tool is deliberately **not** a live run. It drives ``ChildEnglishProfile``
through the same fake event source the component tests use, with a synthetic
clock and no audio, network, ASR, LLM, or TTS. It proves the profile-side state
machine can produce a parent level change and scaffolding evidence, and writes
a valid parent-report JSON.

TTFT / latency is *not* fabricated. The parent report shows
``avg_response_latency_ms = 0`` because no gateway latency sample was supplied;
that is exactly what the real gateway produces when it has no measurement. Live
TTFT evidence must come from the 5-minute recording (see ``docs/DEMO.md``).

By default the report is written outside the repository, in a sibling of the
main checkout: ``../ccmamaenglish-demo-evidence/parent-report-synthetic.json``.
Use ``--out`` to write elsewhere (for example the clearly-labelled sample under
``docs/examples/``).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

# Allow ``.venv/bin/python tools/demo_evidence.py`` from the repo root to import
# the reusable fake event source in ``tests/support/``.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ccmamaenglish.profiles.base import DEFAULT_AWAY_SILENCE_SECONDS  # noqa: E402
from ccmamaenglish.profiles.child_english import ChildEnglishProfile  # noqa: E402
from ccmamaenglish.report_store import persist_parent_report  # noqa: E402
from tests.support.event_source import FakeGatewayEventSource  # noqa: E402

SYNTHETIC_SESSION_ID = "demo-evidence-synthetic"
SYNTHETIC_START = 1_700_000_000.0


def _main_checkout_root() -> Path:
    """Root of the main checkout, even when run from a linked worktree."""
    try:
        common_dir = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        common_dir = ""
    return Path(common_dir).parent if common_dir else REPO_ROOT


DEFAULT_EVIDENCE_DIR = _main_checkout_root().parent / "ccmamaenglish-demo-evidence"
DEFAULT_REPORT_NAME = "parent-report-synthetic.json"
PROFILE_LOGGER = "ccmamaenglish.profiles.child_english.profile"
_SCAFFOLD_LOG_RE = re.compile(r"^scaffold step (\d):")

LATENCY_NOTE = (
    "0 = no gateway TTFT sample or latency sample was supplied; this "
    "synthetic run does not measure live latency."
)


class SyntheticClock:
    """A deterministic wall clock: every call advances one minute."""

    def __init__(self, start: float = SYNTHETIC_START, step: float = 60.0) -> None:
        self._now = start
        self._step = step

    def __call__(self) -> float:
        now = self._now
        self._now += self._step
        return now


def _at(offset_seconds: float) -> float:
    """A coherent wall-clock time inside the synthetic session."""
    return SYNTHETIC_START + offset_seconds


class LogCapture(logging.Handler):
    """Collect formatted profile log lines for the evidence summary."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _speak(
    source: FakeGatewayEventSource,
    profile: ChildEnglishProfile,
    text: str,
    *,
    start: float,
    end: float,
    confidence: float = 0.93,
    ai_text: str | None = None,
) -> None:
    """Replay one child turn and pair a fixed assistant reply with it."""
    source.speak(text, confidence=confidence, start=start, end=end)
    if ai_text is not None:
        profile.on_assistant_utterance(ai_text)


def _run_scripted_session() -> tuple[
    ChildEnglishProfile, FakeGatewayEventSource, list[str]
]:
    """Run the deterministic 5-minute-demo moments at profile level."""
    profile = ChildEnglishProfile(
        age=5,
        initial_level_override=2,
        clock=SyntheticClock(),
        session_id=SYNTHETIC_SESSION_ID,
        child_id="demo-child",
    )
    source = FakeGatewayEventSource(profile)

    capture = LogCapture()
    logger = logging.getLogger(PROFILE_LOGGER)
    previous_level = logger.level
    logger.addHandler(capture)
    logger.setLevel(logging.INFO)
    try:
        source.session_start()
        # Child-led, out-of-pool topic; fluent turns no longer auto-upgrade.
        _speak(
            source,
            profile,
            "I like dinosaurs.",
            start=_at(1.0),
            end=_at(2.0),
            ai_text="Dinosaurs! I like dinosaurs.",
        )
        _speak(
            source,
            profile,
            "I see a big dinosaur.",
            start=_at(3.0),
            end=_at(4.0),
            ai_text="Wow! A big dinosaur.",
        )
        # The Parent Panel raises the level by hand (ADR-0004): L2 -> L3.
        profile.on_parent_level_adjust(1)
        # Three stuck turns walk the full scaffolding ladder 1 -> 2 -> 3.
        _speak(
            source,
            profile,
            "我不知道。",
            start=_at(5.0),
            end=_at(6.0),
            ai_text="Try 'big'.",
        )
        _speak(
            source,
            profile,
            "我不会。",
            start=_at(7.0),
            end=_at(8.0),
            ai_text="I see a big dinosaur.",
        )
        _speak(
            source,
            profile,
            "教我。",
            start=_at(9.0),
            end=_at(10.0),
            ai_text="Let's try a new game.",
        )
        # Thinking pause -> gentle scaffold; away -> re-prompt -> goodbye.
        # The timer checkpoints are proactive-only; the 3s gap is also observed
        # (as the real gateway does on speech onset), so it contributes to the
        # report's actual silence total.
        source.proactive_silence(3.0)
        source.observe_silence(3.0)
        source.proactive_silence(DEFAULT_AWAY_SILENCE_SECONDS)
        source.proactive_silence(DEFAULT_AWAY_SILENCE_SECONDS)
        source.session_end()
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)

    return profile, source, capture.messages


def _proactive_events(
    source: FakeGatewayEventSource,
) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for event in source.events:
        instruction = event.instruction
        if instruction is None or not instruction.proactive_text:
            continue
        events.append(
            {
                "event": str(event.name),
                "text": instruction.proactive_text,
                "end_session": instruction.end_session,
                "duration": event.duration,
            }
        )
    return events


def _level_change(report: dict[str, object]) -> dict[str, object] | None:
    events = report.get("level_change_events", [])
    if not isinstance(events, list):
        return None
    for event in events:
        if isinstance(event, dict) and event.get("reason") == "parent_adjust":
            return {
                "from": event.get("from"),
                "to": event.get("to"),
                "reason": event.get("reason"),
            }
    return None


def build_demo_evidence() -> tuple[dict[str, object], dict[str, object]]:
    """Run the scripted session and return ``(parent_report, evidence_summary)``."""
    profile, source, log_lines = _run_scripted_session()
    report = profile.build_parent_report()

    metrics = report["metrics"]
    session = report["session"]
    assert isinstance(metrics, dict) and isinstance(session, dict)
    scaffold_steps = [
        int(match.group(1))
        for message in log_lines
        if (match := _SCAFFOLD_LOG_RE.match(message))
    ]
    summary: dict[str, object] = {
        "synthetic": True,
        "session_id": session["session_id"],
        "initial_level": session["initial_level"],
        "final_level": session["final_level"],
        "level_change": _level_change(report),
        "scaffold_count": metrics["scaffold_count"],
        "scaffold_steps": scaffold_steps,
        "scaffold_log_lines": [
            message for message in log_lines if message.startswith("scaffold step")
        ],
        "total_turns": metrics["total_turns"],
        "fluent_count": metrics["fluent_count"],
        "stuck_count": metrics["stuck_count"],
        "proactive_events": _proactive_events(source),
        "avg_response_latency_ms": metrics["avg_response_latency_ms"],
        "latency_note": LATENCY_NOTE,
    }
    return report, summary


def default_report_path() -> Path:
    """Where the tool writes when ``--out`` is omitted (outside the repo)."""
    return DEFAULT_EVIDENCE_DIR / DEFAULT_REPORT_NAME


def write_report(report: dict[str, object], out: Path) -> str:
    """Persist the report at ``out`` and return the written path."""
    written = persist_parent_report(report, report_path=out)
    if written is None:  # pragma: no cover - explicit path always writes
        raise RuntimeError(f"report was not written to {out}")
    return written


def _print_evidence(summary: dict[str, object], path: str) -> None:
    print("=== SYNTHETIC DEMO EVIDENCE — NOT A LIVE RUN ===")
    print(f"report_path: {path}")
    print(f"session_id: {summary['session_id']}")
    print(
        "level: "
        f"{summary['initial_level']} -> {summary['final_level']} "
        f"(level_change={summary['level_change']})"
    )
    print(
        "turns: "
        f"{summary['total_turns']} total, "
        f"{summary['fluent_count']} fluent, "
        f"{summary['stuck_count']} stuck"
    )
    print(
        "scaffolding: "
        f"count={summary['scaffold_count']} steps={summary['scaffold_steps']}"
    )
    print(
        "latency: "
        f"avg_response_latency_ms={summary['avg_response_latency_ms']} "
        f"({summary['latency_note']})"
    )
    print("proactive events:")
    for event in summary["proactive_events"]:  # type: ignore[union-attr]
        print(
            f"  - {event['event']}: text={event['text']!r} "
            f"end_session={event['end_session']}"
        )
    print("--- evidence fields (JSON) ---")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate SYNTHETIC demo evidence (no audio/network/live latency)."
        )
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=(
            "Report path. Defaults to "
            f"{default_report_path()} (outside the repo)."
        ),
    )
    args = parser.parse_args(argv)

    report, summary = build_demo_evidence()
    target = args.out if args.out is not None else default_report_path()
    path = write_report(report, target)
    summary["report_path"] = path
    _print_evidence(summary, path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
