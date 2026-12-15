"""POST /api/auth/recover — verify 1-time recovery code, rotate it, and issue session."""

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
from calm_signal.web_api.auth import issue_session_cookie, recover_account_with_code  # noqa: E402
from calm_signal.web_api.http import is_https_request, read_json_body, send_error_json, send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if not boot.require_csrf(self):
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "auth_recover", max_hits=10, window_sec=300):
                return
            body = read_json_body(self)
            email = str(body.get("email") or "")
            recovery_code = str(body.get("recovery_code") or "")
            user_row, new_code = recover_account_with_code(db, email, recovery_code)
            cookie = issue_session_cookie(user_row, secure=is_https_request(self))
            send_json(
                self,
                200,
                {"ok": True, "user": user_row, "new_recovery_code": new_code},
                extra_headers=[("Set-Cookie", cookie)],
            )
        except ValueError as exc:
            send_error_json(self, 400, "INVALID_RECOVERY", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "RECOVER_FAILED", str(exc)[:200])
