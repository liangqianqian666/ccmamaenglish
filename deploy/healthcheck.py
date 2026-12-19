"""Container health check: LiveKit worker health endpoint.

The worker serves HTTP on 127.0.0.1:8081 by default and returns 200 only
once it is registered and connected to LiveKit (503 while connecting).
"""

from __future__ import annotations

import urllib.request

HEALTH_URL = "http://127.0.0.1:8081/"


def main() -> int:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=3) as response:
            return 0 if response.status == 200 else 1
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
