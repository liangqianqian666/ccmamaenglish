"""The synthetic demo-evidence tool produces a valid parent report.

This is deliberately *not* a live run: there is no audio, network, or TTFT
measurement. The report proves the profile-side state machine can produce the
upgrade and scaffolding evidence the 5-minute demo needs, with latency left at
the gateway's "no sample supplied" value of 0.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools.demo_evidence import (
    build_demo_evidence,
    default_report_path,
    main,
    write_report,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_evidence_report_has_the_parent_report_shape() -> None:
    report, _ = build_demo_evidence()

    assert set(report) == {
        "session",
        "metrics",
        "level_change_events",
        "turns",
    }
    assert set(report["session"]) == {
        "session_id",
        "child_id",
        "started_at",
        "ended_at",
        "duration_seconds",
        "initial_level",
        "final_level",
    }
    assert set(report["metrics"]) == {
        "total_turns",
        "fluent_count",
        "chinese_fluent_count",
        "help_request_count",
        "stuck_count",
        "scaffold_count",
        "avg_response_latency_ms",
        "silence_total_ms",
        "vocab_unique",
        "vocab_target_hit",
        "level_change_events",
        "false_interruption_count",
        "barge_in_count",
        "avg_barge_in_response_ms",
    }


def test_evidence_report_contains_a_parent_level_change_and_scaffolding() -> None:
    report, _ = build_demo_evidence()

    session = report["session"]
    events = report["level_change_events"]
    turns = report["turns"]

    assert session["initial_level"] == 2
    assert session["final_level"] == 3
    assert events
    assert events[0]["reason"] == "parent_adjust"
    assert events[0]["from"] == 2
    assert events[0]["to"] == 3
    assert report["metrics"]["scaffold_count"] >= 1
    assert any(turn["ai_mode"] == "scaffolding" for turn in turns)
    assert any(turn["is_stuck_highlight"] for turn in turns)


def test_evidence_report_is_deterministic_and_never_invents_latency() -> None:
    first, first_summary = build_demo_evidence()
    second, second_summary = build_demo_evidence()

    assert first == second
    assert first_summary == second_summary
    assert first_summary["synthetic"] is True
    assert first["metrics"]["avg_response_latency_ms"] == 0
    assert first_summary["avg_response_latency_ms"] == 0
    assert "no gateway TTFT sample" in first_summary["latency_note"]


def test_evidence_report_is_json_serializable_and_contains_no_audio() -> None:
    report, _ = build_demo_evidence()

    assert json.loads(json.dumps(report)) == report

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                assert "audio" not in key.casefold()
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        else:
            assert not isinstance(value, (bytes, bytearray))

    walk(report)


def test_evidence_summary_shows_the_scripted_moments() -> None:
    _, summary = build_demo_evidence()

    proactive = summary["proactive_events"]
    assert proactive
    assert any(event["text"] for event in proactive)
    assert any(event["end_session"] is True for event in proactive)
    assert [event["text"] for event in proactive if event["end_session"]][0]
    assert summary["level_change"] == {
        "from": 2,
        "to": 3,
        "reason": "parent_adjust",
    }
    assert len(summary["scaffold_steps"]) >= 2


def test_write_report_and_the_cli_write_bytes_identical_to_the_report(
    tmp_path: Path, capsys: Any
) -> None:
    report, summary = build_demo_evidence()

    direct = tmp_path / "direct.json"
    written = write_report(report, direct)
    assert written == str(direct)
    assert json.loads(direct.read_text(encoding="utf-8")) == report

    cli_out = tmp_path / "cli.json"
    assert main(["--out", str(cli_out)]) == 0
    assert json.loads(cli_out.read_text(encoding="utf-8")) == report

    printed = capsys.readouterr().out
    assert "SYNTHETIC" in printed
    assert summary["session_id"] in printed
    assert summary["final_level"] == 3


def test_default_report_path_is_outside_the_repository() -> None:
    path = default_report_path()

    assert path.is_absolute()
    assert REPO_ROOT not in path.parents
