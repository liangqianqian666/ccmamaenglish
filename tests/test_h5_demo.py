"""Ticket 12: silent-screen H5 demo server and page.

All tests are audio- and network-free: token signing is offline, and the HTTP
server tests bind an ephemeral loopback port only. No real secrets are used.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import jwt
import pytest

from ccmamaenglish.config import MissingEnvError
from tools import h5_demo

FAKE_SECRET = "test-secret-test-secret-test-secret"
FAKE_ENV = {
    "LIVEKIT_URL": "wss://demo.invalid",
    "LIVEKIT_API_KEY": "testkey",
    "LIVEKIT_API_SECRET": FAKE_SECRET,
}
FORBIDDEN_GRANTS = (
    "roomCreate",
    "roomList",
    "roomRecord",
    "roomAdmin",
    "ingressAdmin",
    "agent",
)


def claims_of(token: str) -> dict[str, Any]:
    return jwt.decode(token, FAKE_SECRET, algorithms=["HS256"])


def fake_config() -> h5_demo.H5Config:
    return h5_demo.H5Config.from_env(FAKE_ENV)


def test_minted_token_joins_a_server_generated_room() -> None:
    config = fake_config()

    claims = claims_of(h5_demo.mint_join_token(config))

    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["room"].startswith("cc-demo-")
    assert claims["iss"] == "testkey"


def test_each_token_request_gets_a_fresh_room_so_livekit_dispatches_a_new_agent() -> None:
    config = fake_config()

    first = claims_of(h5_demo.mint_join_token(config))
    second = claims_of(h5_demo.mint_join_token(config))

    assert first["video"]["room"].startswith("cc-demo-")
    assert second["video"]["room"].startswith("cc-demo-")
    assert first["video"]["room"] != second["video"]["room"]


def test_minted_token_is_mic_only_and_may_publish_parent_data() -> None:
    config = fake_config()

    video = claims_of(h5_demo.mint_join_token(config))["video"]

    assert video["canPublish"] is True
    assert video["canPublishSources"] == ["microphone"]
    assert video["canSubscribe"] is True
    # The Parent Panel sends its commands over the data channel (ADR-0005).
    assert video["canPublishData"] is True
    for grant in FORBIDDEN_GRANTS:
        assert not video.get(grant), f"child token must not grant {grant}"


def test_minted_token_has_a_short_ttl() -> None:
    config = fake_config()

    claims = claims_of(h5_demo.mint_join_token(config))

    lifetime = claims["exp"] - claims["nbf"]
    assert 14 * 60 < lifetime <= 15 * 60


def test_minted_token_generates_a_fresh_child_identity_each_time() -> None:
    config = fake_config()

    first = claims_of(h5_demo.mint_join_token(config))
    second = claims_of(h5_demo.mint_join_token(config))

    assert first["sub"].startswith("child-")
    assert second["sub"].startswith("child-")
    assert first["sub"] != second["sub"]


def test_page_path_points_at_a_single_html_file() -> None:
    assert h5_demo.PAGE.name == "index.html"
    assert Path(h5_demo.PAGE).is_file()


def page_html() -> str:
    return h5_demo.PAGE.read_text(encoding="utf-8")


def test_page_has_one_start_pause_control_and_a_static_scene() -> None:
    html = page_html()

    assert html.count('id="btn"') == 1
    assert 'data-state="paused"' in html
    assert 'aria-label="开始"' in html
    assert html.count("<svg") >= 3  # static scene plus play/pause icons


def test_page_wires_start_pause_and_mic_semantics() -> None:
    html = page_html()

    for call in (
        "room.startAudio()",
        "setMicrophoneEnabled(true)",
        "setMicrophoneEnabled(false)",
        "publishDefaults: { stopMicTrackOnMute: true }",
        "disconnect(true)",
        "fetch('/token'",
    ):
        assert call in html, f"page is missing {call}"


def test_page_uses_the_pinned_cdn_bundle() -> None:
    html = page_html()

    assert "livekit-client@2.24.1/dist/livekit-client.umd.js" in html
    assert "@latest" not in html


def test_page_is_static_while_idle() -> None:
    html = page_html()

    assert "@keyframes" not in html
    assert "requestAnimationFrame" not in html
    assert "<video" not in html


def test_inline_script_is_valid_javascript() -> None:
    scripts = re.findall(
        r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", page_html(), flags=re.S | re.I
    )
    assert scripts, "page has no inline <script>"

    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed; inline script syntax check skipped")

    for script in scripts:
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as fh:
            fh.write(script)
            fh.flush()
            result = subprocess.run(
                [node, "--check", fh.name], capture_output=True, text=True, check=False
            )
        assert result.returncode == 0, result.stderr


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_body = False
        self._in_script = 0
        self.texts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body":
            self._in_body = True
        elif tag in ("script", "style"):
            self._in_script += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "body":
            self._in_body = False
        elif tag in ("script", "style") and self._in_script:
            self._in_script -= 1

    def handle_data(self, data: str) -> None:
        if self._in_body and not self._in_script and data.strip():
            self.texts.append(data.strip())


def test_page_puts_level_transcript_and_exit_on_the_main_screen() -> None:
    html = page_html()

    for control in (
        "level",
        "level-down",
        "level-up",
        "toggle-transcript",
        "exit-chat",
        "transcript",
    ):
        assert f'id="{control}"' in html, f"page is missing the {control!r} control"
    # Nothing is hidden behind a parent menu any more.
    assert 'id="parent-panel"' not in html
    assert 'id="parent-entry"' not in html
    # 退出聊天 needs a previous page to return to; standalone (no referrer) it
    # stays hidden.
    assert 'id="exit-chat" type="button" hidden' in html
    assert "document.referrer" in html
    # The transcript scroll area sits in the lower half and starts visible.
    assert "height:50vh" in html
    assert 'id="transcript" hidden' not in html
    # Rendered text is inserted with textContent, never innerHTML.
    assert "innerHTML" not in html


def test_page_body_shows_only_control_chrome_when_idle() -> None:
    collector = _VisibleText()
    collector.feed(page_html())

    assert set(collector.texts) <= {
        "当前难度",
        "-",
        "难度−",
        "难度＋",
        "退出聊天",
        "隐藏文本",
    }


def test_page_wires_the_parent_data_channel() -> None:
    html = page_html()

    for call in (
        "RoomEvent.DataReceived",
        "RoomEvent.ParticipantDisconnected",
        "history.back()",
        "publishData(",
        "topic: PARENT_TOPIC",
        "PARENT_TOPIC = 'cc-parent'",
        "parent.level_adjust",
        "parent.exit",
        "child_transcript",
        "assistant_transcript",
        "child_name",
        "localStorage",
        "textContent",
    ):
        assert call in html, f"page is missing {call}"


def test_page_renders_streaming_transcript_messages_under_the_silent_screen_contract() -> None:
    html = page_html()

    # Interim lines update in place; final lines freeze the line and start a new one.
    assert "msg.final !== false" in html
    assert "activeTranscriptLines" in html
    # The rendering stays static and text-only (spec 0005 / silent-screen guard).
    assert "innerHTML" not in html
    assert "@keyframes" not in html
    assert "requestAnimationFrame" not in html
    assert "height:50vh" in html


def test_page_sends_startup_chain_telemetry_over_the_parent_channel() -> None:
    html = page_html()

    for call in (
        "performance.now()",
        "cc.telemetry",
        "RoomEvent.ParticipantConnected",
        "client.page_load",
        "client.tap_to_token",
        "client.token_to_connect",
        "remoteParticipants.size",
    ):
        assert call in html, f"page is missing {call}"


def test_missing_livekit_credentials_fail_loudly() -> None:
    with pytest.raises(MissingEnvError) as raised:
        h5_demo.H5Config.from_env({})

    assert set(raised.value.missing) == {"LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"}


def test_partial_credentials_name_only_the_missing_variables() -> None:
    env = {"LIVEKIT_URL": "wss://demo.invalid", "LIVEKIT_API_KEY": "testkey"}

    with pytest.raises(MissingEnvError) as raised:
        h5_demo.H5Config.from_env(env)

    assert raised.value.missing == ("LIVEKIT_API_SECRET",)


@pytest.fixture()
def server() -> Iterator[tuple[h5_demo.H5Config, ThreadingHTTPServer]]:
    config = fake_config()
    httpd = h5_demo.make_server(config, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield config, httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def fetch(server: ThreadingHTTPServer, path: str) -> tuple[int, dict[str, str], bytes]:
    host, port = server.server_address[:2]
    request = urllib.request.Request(f"http://{host}:{port}{path}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            headers = {k.lower(): v for k, v in response.headers.items()}
            return response.status, headers, response.read()
    except urllib.error.HTTPError as error:
        headers = {k.lower(): v for k, v in error.headers.items()}
        return error.code, headers, error.read()


def test_server_serves_the_single_page_at_the_root(server: tuple[h5_demo.H5Config, ThreadingHTTPServer]) -> None:
    _, httpd = server

    status, headers, body = fetch(httpd, "/")

    assert status == 200
    assert headers["content-type"].startswith("text/html")
    assert body == h5_demo.PAGE.read_bytes()


def test_token_endpoint_returns_url_and_a_token_for_a_server_generated_room(
    server: tuple[h5_demo.H5Config, ThreadingHTTPServer],
) -> None:
    config, httpd = server

    status, headers, body = fetch(httpd, "/token")
    payload = json.loads(body)

    assert status == 200
    assert headers["cache-control"] == "no-store"
    assert payload["url"] == config.livekit_url
    assert claims_of(payload["token"])["video"]["room"].startswith("cc-demo-")


def test_token_endpoint_gets_a_fresh_room_on_every_request(
    server: tuple[h5_demo.H5Config, ThreadingHTTPServer],
) -> None:
    _, httpd = server

    first = claims_of(json.loads(fetch(httpd, "/token")[2])["token"])
    second = claims_of(json.loads(fetch(httpd, "/token")[2])["token"])

    assert first["video"]["room"] != second["video"]["room"]


def test_token_endpoint_ignores_client_supplied_room_and_identity(
    server: tuple[h5_demo.H5Config, ThreadingHTTPServer],
) -> None:
    config, httpd = server

    status, _, body = fetch(httpd, "/token?room=evil&identity=mallory&k=whatever")

    assert status == 200
    claims = claims_of(json.loads(body)["token"])
    assert claims["video"]["room"] != "evil"
    assert claims["video"]["room"].startswith("cc-demo-")
    assert claims["sub"] != "mallory"
    assert claims["sub"].startswith("child-")


def test_token_endpoint_enforces_the_optional_gate() -> None:
    config = h5_demo.H5Config(
        livekit_url=FAKE_ENV["LIVEKIT_URL"],
        api_key=FAKE_ENV["LIVEKIT_API_KEY"],
        api_secret=FAKE_SECRET,
        gate="sekrit",
    )
    httpd = h5_demo.make_server(config, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        assert fetch(httpd, "/token")[0] == 403
        assert fetch(httpd, "/token?k=wrong")[0] == 403
        assert fetch(httpd, "/token?k=sekrit")[0] == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()

