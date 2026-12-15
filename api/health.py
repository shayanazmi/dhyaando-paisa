"""GET /api/health — checks DB connectivity and auth provider readiness."""

from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

for _p in Path(__file__).resolve().parents:
    if (_p / "src").is_dir():
        if str(_p / "src") not in sys.path:
            sys.path.insert(0, str(_p / "src"))
        break

from calm_signal.web_api import api_utils as boot  # noqa: E402
from calm_signal.web_api.auth import get_auth_providers  # noqa: E402
from calm_signal.web_api.http import send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        try:
            db = boot.get_db()
            db.query("SELECT 1 AS ok")
            send_json(
                self,
                200,
                {
                    "status": "ok",
                    "db": "connected",
                    "transport": db.transport,
                    "providers": get_auth_providers(),
                },
            )
        except Exception as exc:
            send_json(
                self,
                503,
                {
                    "status": "degraded",
                    "db": "unavailable",
                    "detail": str(exc)[:200],
                    "providers": get_auth_providers(),
                },
            )
