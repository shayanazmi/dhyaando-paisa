"""POST /api/auth/passkey/login_options — begin WebAuthn authentication ceremony."""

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
from calm_signal.web_api.auth import begin_passkey_login, get_rp_context  # noqa: E402
from calm_signal.web_api.http import read_json_body, send_error_json, send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if not boot.require_csrf(self):
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "pk_log_opt", max_hits=30, window_sec=300):
                return
            body = read_json_body(self)
            email = str(body.get("email") or "").strip() or None
            rp_id, _ = get_rp_context(
                self.headers.get("X-Forwarded-Host") or self.headers.get("Host"),
                self.headers.get("X-Forwarded-Proto"),
            )
            res = begin_passkey_login(db, rp_id=rp_id, email=email)
            send_json(self, 200, res)
        except ValueError as exc:
            send_error_json(self, 400, "PASSKEY_LOGIN_ERROR", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "PASSKEY_LOGIN_FAILED", str(exc)[:200])
