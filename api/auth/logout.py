"""POST /api/auth/logout — clear session cookie."""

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
from calm_signal.web_api.auth import clear_session_cookie  # noqa: E402
from calm_signal.web_api.http import is_https_request, send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if not boot.require_csrf(self):
            return
        cookie = clear_session_cookie(secure=is_https_request(self))
        send_json(self, 200, {"ok": True}, extra_headers=[("Set-Cookie", cookie)])
