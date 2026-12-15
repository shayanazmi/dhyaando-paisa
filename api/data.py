"""GET /api/data?kind=... — return authenticated user's personal snapshot JSON."""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

for _p in Path(__file__).resolve().parents:
    if (_p / "src").is_dir():
        if str(_p / "src") not in sys.path:
            sys.path.insert(0, str(_p / "src"))
        break

from calm_signal.web_api import api_utils as boot  # noqa: E402
from calm_signal.web_api.http import get_query_params, send_error_json, send_json  # noqa: E402

ALLOWED_KINDS = {"daily_pulse", "history_series", "weekly_deepdive", "news", "explanations", "health"}


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        user = boot.require_session(self, check_csrf=False)
        if not user:
            return
        qs = get_query_params(self)
        kind = (qs.get("kind") or "").strip()
        if kind not in ALLOWED_KINDS:
            send_error_json(self, 400, "INVALID_KIND", f"Snapshot kind must be one of {sorted(ALLOWED_KINDS)}")
            return
        try:
            db = boot.get_db()
            rows = db.query(
                "SELECT payload_json FROM user_snapshots WHERE user_id = $1 AND kind = $2",
                [user["uid"], kind],
            )
            if not rows:
                send_error_json(self, 404, "SNAPSHOT_NOT_FOUND", "Snapshot not yet computed for this user.")
                return
            payload = rows[0]["payload_json"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            send_json(self, 200, payload)
        except Exception as exc:
            send_error_json(self, 500, "DATA_LOAD_FAILED", str(exc)[:200])
