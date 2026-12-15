"""GET /api/auth/me — return session state, portfolio presence, and available auth providers."""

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
from calm_signal.web_api.http import get_session_user, send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        providers = get_auth_providers()
        user = get_session_user(self)
        if not user or not user.get("uid"):
            send_json(self, 200, {"authenticated": False, "providers": providers})
            return

        uid = user["uid"]
        has_portfolio = False
        has_snapshots = False
        gmail_connected = False
        cred_count = 0
        try:
            db = boot.get_db()
            has_portfolio = bool(db.query("SELECT 1 FROM user_portfolios WHERE user_id = $1", [uid]))
            has_snapshots = bool(db.query("SELECT 1 FROM user_snapshots WHERE user_id = $1 LIMIT 1", [uid]))
            gmail_rows = db.query(
                "SELECT status FROM user_connections WHERE user_id = $1 AND provider = 'google_gmail' LIMIT 1",
                [uid],
            )
            gmail_connected = bool(gmail_rows and gmail_rows[0].get("status") == "active")
            c_rows = db.query("SELECT COUNT(*) AS cnt FROM user_credentials WHERE user_id = $1", [uid])
            cred_count = int(c_rows[0]["cnt"]) if c_rows else 0
        except Exception:
            pass

        send_json(
            self,
            200,
            {
                "authenticated": True,
                "user": {"id": uid, "email": user.get("email"), "name": user.get("name")},
                "providers": providers,
                "has_portfolio": has_portfolio,
                "has_snapshots": has_snapshots,
                "gmail_connected": gmail_connected,
                "credentials_count": cred_count,
            },
        )
