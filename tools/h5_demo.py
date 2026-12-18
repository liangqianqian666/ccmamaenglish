#!/usr/bin/env python3
"""Minimal silent-screen demo server: static H5 page plus a per-session token.

The child page is a single dependency-free HTML file served same-origin with
``/token``. The token endpoint never accepts a room, identity, or grants from
the client: it mints a short-lived, microphone-only, join-only token for a
fresh server-generated room on every request. A new room means LiveKit Cloud
dispatches a fresh agent job, so tapping 开始 again (after 退出聊天 or a page
reload) starts a clean session. See ``README.md`` ("H5 孩子端").
"""

from __future__ import annotations

import datetime
import hmac
import json
import os
import secrets
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from livekit import api

from ccmamaenglish.config import LIVEKIT_VARS, MissingEnvError, load_env_file

ROOT = Path(__file__).resolve().parents[1] / "web" / "h5"
PAGE = ROOT / "index.html"
TOKEN_TTL = datetime.timedelta(minutes=15)
ROOM_PREFIX = "cc-demo-"


@dataclass(frozen=True)
class H5Config:
    """Server-owned demo configuration. Never populated from the request."""

    livekit_url: str
    api_key: str
    api_secret: str
    gate: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> H5Config:
        """Build from an env mapping (defaults to ``os.environ``), failing loudly."""
        source = os.environ if env is None else env
        missing = tuple(name for name in LIVEKIT_VARS if not source.get(name))
        if missing:
            raise MissingEnvError(missing)
        return cls(
            livekit_url=source["LIVEKIT_URL"],
            api_key=source["LIVEKIT_API_KEY"],
            api_secret=source["LIVEKIT_API_SECRET"],
            gate=source.get("CC_H5_GATE", ""),
        )


def new_room() -> str:
    """A fresh server-chosen room name; each token request gets its own room."""
    return f"{ROOM_PREFIX}{secrets.token_hex(3)}"


def mint_join_token(config: H5Config, *, room: str | None = None) -> str:
    """Sign a 15-minute, mic-only, join-only token for a fresh room.

    Data publishing is allowed so the Parent Panel can send its commands
    (``parent.level_adjust`` / ``parent.exit``) over the data channel; the
    only media source remains the microphone (ADR-0005).
    """
    return (
        api.AccessToken(config.api_key, config.api_secret)
        .with_identity(f"child-{secrets.token_hex(4)}")
        .with_name("child")
        .with_ttl(TOKEN_TTL)
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room or new_room(),
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
                can_publish_sources=["microphone"],
            )
        )
        .to_jwt()
    )


def make_server(
    config: H5Config, host: str = "127.0.0.1", port: int = 8000
) -> ThreadingHTTPServer:
    """Create (but do not start) the demo HTTP server."""
    return ThreadingHTTPServer((host, port), _make_handler(config))


def _make_handler(config: H5Config) -> type[SimpleHTTPRequestHandler]:
    class Handler(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, directory=str(ROOT), **kwargs)  # type: ignore[arg-type]

        def do_GET(self) -> None:  # noqa: N802 (stdlib handler naming)
            if urlsplit(self.path).path == "/token":
                self._serve_token()
            else:
                super().do_GET()

        def _serve_token(self) -> None:
            # Optional shared-secret gate. Only ``k`` is read from the request;
            # room, identity, and grants are never client-controlled.
            if config.gate:
                supplied = parse_qs(urlsplit(self.path).query).get("k", [""])[0]
                if not hmac.compare_digest(supplied, config.gate):
                    self.send_error(403)
                    return

            body = json.dumps(
                {"url": config.livekit_url, "token": mint_join_token(config)}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main() -> None:
    load_env_file()
    config = H5Config.from_env()
    host = os.environ.get("CC_H5_HOST", "127.0.0.1")
    port = int(os.environ.get("CC_H5_PORT", "8000"))
    server = make_server(config, host, port)

    cert = os.environ.get("CC_H5_CERT", "")
    key = os.environ.get("CC_H5_KEY", "")
    scheme = "http"
    if cert or key:
        if not (cert and key):
            raise RuntimeError("set both CC_H5_CERT and CC_H5_KEY for TLS")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        scheme = "https"

    print(f"serving {PAGE} at {scheme}://{host}:{port} (fresh room per /token request)")
    if config.gate:
        print("gate enabled: append ?k=<CC_H5_GATE> to the QR URL")
    server.serve_forever()


if __name__ == "__main__":
    main()
