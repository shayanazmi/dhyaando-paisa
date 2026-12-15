"""POST /api/sync — idempotent sync job acquisition + Fluid Compute execution."""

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
from calm_signal.web_api.http import read_json_body, send_error_json, send_json  # noqa: E402
from calm_signal.web_api.pipeline_runner import acquire_sync_job, run_user_sync  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        user = boot.require_session(self, check_csrf=True)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "user_sync", max_hits=10, window_sec=300):
                return
            body = read_json_body(self)
            mode = str(body.get("mode") or "weekly")
            if mode not in ("daily", "weekly"):
                mode = "weekly"
            uid = user["uid"]
            job_id, should_execute = acquire_sync_job(db, uid)
            if not should_execute:
                send_json(self, 202, {"job_id": job_id, "status": "running", "deduplicated": True})
                return

            result = run_user_sync(db, uid, job_id, mode=mode)
            status_code = 200 if result.get("status") == "completed" else 422
            send_json(self, status_code, {"job_id": job_id, **result})
        except Exception as exc:
            send_error_json(self, 500, "SYNC_ERROR", str(exc)[:200])
