"""GET /api/auth/google/gmail_connect — incremental gmail.readonly OAuth for logged-in user."""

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
from calm_signal.web_api.auth import build_google_auth_redirect, get_rp_context  # noqa: E402
from calm_signal.web_api.http import is_https_request, send_error_json, send_redirect  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        user = boot.require_session(self, check_csrf=False)
        if not user:
            return
        try:
            _, origin = get_rp_context(
                self.headers.get("X-Forwarded-Host") or self.headers.get("Host"),
                self.headers.get("X-Forwarded-Proto"),
            )
            url, cookie_hdr = build_google_auth_redirect(
                origin,
                mode="gmail_connect",
                user_id=user["uid"],
                secure=is_https_request(self),
            )
            send_redirect(self, url, extra_headers=[("Set-Cookie", cookie_hdr)])
        except RuntimeError as exc:
            send_error_json(self, 501, "GMAIL_NOT_CONFIGURED", str(exc))
