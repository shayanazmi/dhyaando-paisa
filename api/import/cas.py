"""POST /api/import/cas — stateless in-memory parser for CAS PDF, Broker CSV, or Allotment Email text."""

from __future__ import annotations

import base64
import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

for _p in Path(__file__).resolve().parents:
    if (_p / "src").is_dir():
        if str(_p / "src") not in sys.path:
            sys.path.insert(0, str(_p / "src"))
        break

from calm_signal.providers.cas_import import (  # noqa: E402
    RasterizedPdfError,
    WrongCasPasswordError,
    parse_broker_csv_text,
    parse_cas_pdf_bytes,
    resolve_imported_schemes,
)
from calm_signal.providers.gmail_sync import build_scheme_matchers, parse_allotment_email_text  # noqa: E402
from calm_signal.web_api import api_utils as boot  # noqa: E402
from calm_signal.web_api.http import read_json_body, send_error_json, send_json  # noqa: E402

MAX_IMPORT_BYTES = 4_194_304  # 4 MiB (< 4.5 MB Vercel Function limit)


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        user = boot.require_session(self, check_csrf=True)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "import_preview", max_hits=20, window_sec=300):
                return
            body = read_json_body(self, max_bytes=MAX_IMPORT_BYTES)
            kind = str(body.get("kind") or "cas_pdf").strip().lower()

            existing_cfg: dict = {}
            rows = db.query("SELECT config_json FROM user_portfolios WHERE user_id = $1", [user["uid"]])
            if rows and rows[0].get("config_json"):
                existing_cfg = (
                    json.loads(rows[0]["config_json"])
                    if isinstance(rows[0]["config_json"], str)
                    else rows[0]["config_json"]
                )

            if kind == "cas_pdf":
                b64 = str(body.get("pdf_base64") or "").strip()
                if not b64:
                    raise ValueError("Missing CAS PDF file payload.")
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                pdf_bytes = base64.b64decode(b64)
                if len(pdf_bytes) > 3_500_000:
                    raise ValueError("CAS PDF exceeds 3.5 MB limit.")
                password = str(body.get("password") or "")
                parsed = parse_cas_pdf_bytes(pdf_bytes, password, existing_cfg)
                resolved = resolve_imported_schemes(parsed)
                send_json(self, 200, resolved)
            elif kind == "csv":
                csv_text = str(body.get("csv_text") or "").strip()
                if not csv_text:
                    raise ValueError("CSV text is empty.")
                parsed = parse_broker_csv_text(csv_text, existing_cfg)
                resolved = resolve_imported_schemes(parsed)
                send_json(self, 200, resolved)
            elif kind == "email_text":
                email_text = str(body.get("email_text") or "").strip()
                if not email_text:
                    raise ValueError("Paste allotment or CDSL email text first.")
                email_date = str(body.get("email_date") or "2026-01-05")[:10]
                isin_map, aliases = build_scheme_matchers(existing_cfg)
                events = parse_allotment_email_text(email_text, email_date, isin_map, aliases)
                resolved = resolve_imported_schemes(
                    {"lots": events, "lot_count": len(events), "redemptions_applied": 0, "warnings": []}
                )
                send_json(self, 200, resolved)
            else:
                raise ValueError(f"Unsupported import kind: {kind!r}")
        except WrongCasPasswordError as exc:
            send_error_json(self, 400, "WRONG_CAS_PASSWORD", str(exc))
        except RasterizedPdfError as exc:
            send_error_json(self, 400, "RASTERIZED_PDF", str(exc))
        except ValueError as exc:
            send_error_json(self, 400, "IMPORT_ERROR", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "IMPORT_FAILED", str(exc)[:200])
