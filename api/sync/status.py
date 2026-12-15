"""GET /api/sync/status — return latest sync job progress for the authenticated user."""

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
from calm_signal.web_api.http import get_query_params, send_error_json, send_json  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        user = boot.require_session(self, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            qs = get_query_params(self)
            job_id = (qs.get("job_id") or "").strip()
            if job_id:
                rows = db.query(
                    "SELECT job_id, status, stage, error_code, error_detail, created_at, finished_at FROM sync_jobs WHERE job_id = $1 AND user_id = $2",
                    [job_id, user["uid"]],
                )
            else:
                rows = db.query(
                    "SELECT job_id, status, stage, error_code, error_detail, created_at, finished_at FROM sync_jobs WHERE user_id = $1 ORDER BY created_at DESC LIMIT 1",
                    [user["uid"]],
                )
            if not rows:
                send_json(self, 200, {"status": "none"})
                return
            row = {k: (str(v) if v is not None and k.endswith("_at") else v) for k, v in rows[0].items()}
            send_json(self, 200, row)
        except Exception as exc:
            send_error_json(self, 500, "SYNC_STATUS_FAILED", str(exc)[:200])
