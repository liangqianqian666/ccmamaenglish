"""Worker local HTTP server binds loopback by default."""

from __future__ import annotations

from ccmamaenglish.gateway import main as gateway_main


def _run_and_capture(monkeypatch):
    captured = {}
    monkeypatch.setattr(gateway_main, "load_env_file", lambda: None)
    monkeypatch.setattr(
        gateway_main.cli,
        "run_app",
        lambda options: captured.setdefault("host", options.host),
    )
    gateway_main.main()
    return captured["host"]


def test_worker_http_binds_loopback_by_default(monkeypatch) -> None:
    monkeypatch.delenv("CC_AGENT_HOST", raising=False)
    assert _run_and_capture(monkeypatch) == "127.0.0.1"


def test_worker_http_host_is_env_configurable(monkeypatch) -> None:
    monkeypatch.setenv("CC_AGENT_HOST", "0.0.0.0")
    assert _run_and_capture(monkeypatch) == "0.0.0.0"
