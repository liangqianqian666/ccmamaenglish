"""Guards for the gateway container deployment config."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
DOCKERFILE = REPO_ROOT / "Dockerfile"
HEALTHCHECK = REPO_ROOT / "deploy" / "healthcheck.py"


def _compose() -> dict[str, Any]:
    data = yaml.safe_load(COMPOSE_FILE.read_text())
    assert isinstance(data, dict)
    return data


def _load_healthcheck() -> Any:
    spec = importlib.util.spec_from_file_location("cc_healthcheck", HEALTHCHECK)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gateway_compose_is_hardened_host_network() -> None:
    service = _compose()["services"]["gateway"]

    assert service["network_mode"] == "host"
    assert "ports" not in service
    assert ".env" in service["env_file"]
    assert service["read_only"] is True
    assert "ALL" in service["cap_drop"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert service["restart"] == "unless-stopped"
    assert service["environment"]["HOME"] == "/tmp"
    assert service["logging"]["driver"] == "json-file"
    assert service["logging"]["options"]["max-size"] == "10m"
    assert service["logging"]["options"]["max-file"] == "5"
    assert service["healthcheck"]["test"] == [
        "CMD",
        "python",
        "/usr/local/bin/cc-healthcheck",
    ]


def test_dockerfile_runs_non_root_and_ships_healthcheck() -> None:
    text = DOCKERFILE.read_text()
    assert re.search(r"^USER ccmama$", text, re.M)
    assert "COPY deploy/healthcheck.py /usr/local/bin/cc-healthcheck" in text
    assert 'CMD ["cc-agent", "start"]' in text
    assert "pip install --no-deps ." in text
    assert "HEALTHCHECK" in text


def test_healthcheck_queries_loopback_worker_endpoint() -> None:
    text = HEALTHCHECK.read_text()
    assert "http://127.0.0.1:8081/" in text


class _FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_healthcheck_exit_codes(monkeypatch) -> None:
    module = _load_healthcheck()

    monkeypatch.setattr(
        module.urllib.request, "urlopen", lambda *a, **k: _FakeResponse(200)
    )
    assert module.main() == 0

    monkeypatch.setattr(
        module.urllib.request, "urlopen", lambda *a, **k: _FakeResponse(503)
    )
    assert module.main() == 1

    def _fail(*args: object, **kwargs: object) -> object:
        raise OSError("connection refused")

    monkeypatch.setattr(module.urllib.request, "urlopen", _fail)
    assert module.main() == 1
