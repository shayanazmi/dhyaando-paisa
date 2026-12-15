"""POST /api/auth/passkey/register_verify — verify WebAuthn attestation & issue session + recovery code."""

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
from calm_signal.web_api.auth import (  # noqa: E402
    finish_passkey_registration,
    get_rp_context,
    issue_session_cookie,
)
from calm_signal.web_api.http import is_https_request, read_json_body, send_error_json, send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if not boot.require_csrf(self):
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "pk_reg_ver", max_hits=20, window_sec=300):
                return
            body = read_json_body(self)
            challenge_id = str(body.get("challenge_id") or "")
            credential = body.get("credential")
            device_name = str(body.get("device_name") or "This device")
            if not challenge_id or not isinstance(credential, dict):
                raise ValueError("Missing passkey challenge_id or credential payload.")

            rp_id, origin = get_rp_context(
                self.headers.get("X-Forwarded-Host") or self.headers.get("Host"),
                self.headers.get("X-Forwarded-Proto"),
            )
            user_row, recovery_code = finish_passkey_registration(
                db,
                challenge_id=challenge_id,
                credential_json=credential,
                device_name=device_name,
                rp_id=rp_id,
                expected_origin=origin,
            )
            cookie = issue_session_cookie(user_row, secure=is_https_request(self))
            send_json(
                self,
                200,
                {"ok": True, "user": user_row, "recovery_code": recovery_code},
                extra_headers=[("Set-Cookie", cookie)],
            )
        except ValueError as exc:
            send_error_json(self, 400, "PASSKEY_VERIFY_ERROR", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "PASSKEY_VERIFY_FAILED", str(exc)[:200])
