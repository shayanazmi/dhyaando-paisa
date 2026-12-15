"""GET /api/auth/google/callback — handle optional Google OAuth2 callback & set session."""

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
from calm_signal.web_api.auth import handle_google_callback, issue_session_cookie  # noqa: E402
from calm_signal.web_api.crypto import OAUTH_STATE_COOKIE_NAME, build_cookie_header  # noqa: E402
from calm_signal.web_api.http import (  # noqa: E402
    get_cookie,
    get_query_params,
    is_https_request,
    send_error_json,
    send_redirect,
)


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        try:
            qs = get_query_params(self)
            code = qs.get("code") or ""
            state = qs.get("state") or ""
            if not code or not state:
                raise ValueError("Missing OAuth code or state parameter.")
            db = boot.get_db()
            state_cookie = get_cookie(self, OAUTH_STATE_COOKIE_NAME)
            user_row = handle_google_callback(db, code=code, state=state, state_cookie=state_cookie)
            https = is_https_request(self)
            sess_cookie = issue_session_cookie(user_row, secure=https)
            clear_state = build_cookie_header(OAUTH_STATE_COOKIE_NAME, "", max_age=0, secure=https)
            send_redirect(
                self,
                "/",
                extra_headers=[("Set-Cookie", sess_cookie), ("Set-Cookie", clear_state)],
            )
        except ValueError as exc:
            send_error_json(self, 400, "OAUTH_ERROR", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "OAUTH_FAILED", str(exc)[:200])
