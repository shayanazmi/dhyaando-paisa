"""GET /api/cron/daily — scheduled daily refresh across active users (CRON_SECRET guarded)."""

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
from calm_signal.web_api.http import send_error_json, send_json  # noqa: E402
from calm_signal.web_api.pipeline_runner import run_scheduled_fanout  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if not boot.verify_cron_auth(self):
            return
        try:
            db = boot.get_db()
            send_json(self, 200, run_scheduled_fanout(db, mode="daily"))
        except Exception as exc:
            send_error_json(self, 500, "CRON_DAILY_FAILED", str(exc)[:200])
