"""POST /api/auth/passkey/register_options — begin WebAuthn registration ceremony."""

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
from calm_signal.web_api.auth import begin_passkey_registration, get_rp_context  # noqa: E402
from calm_signal.web_api.http import (  # noqa: E402
    get_session_user,
    read_json_body,
    send_error_json,
    send_json,
)


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if not boot.require_csrf(self):
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "pk_reg_opt", max_hits=20, window_sec=300):
                return
            body = read_json_body(self)
            session = get_session_user(self)
            existing_uid = session["uid"] if (session and session.get("uid")) else None
            email = str(session["email"] if existing_uid else (body.get("email") or ""))
            display_name = str(body.get("display_name") or (session.get("name") if session else "") or "")
            rp_id, _ = get_rp_context(
                self.headers.get("X-Forwarded-Host") or self.headers.get("Host"),
                self.headers.get("X-Forwarded-Proto"),
            )
            res = begin_passkey_registration(
                db,
                email=email,
                display_name=display_name,
                rp_id=rp_id,
                existing_user_id=existing_uid,
            )
            send_json(self, 200, res)
        except ValueError as exc:
            send_error_json(self, 400, "PASSKEY_REG_ERROR", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "PASSKEY_REG_FAILED", str(exc)[:200])
