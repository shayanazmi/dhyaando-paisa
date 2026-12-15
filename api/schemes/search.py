"""GET /api/schemes/search?q=... — live AMFI scheme search for Manual SIP Builder & unmapped resolver."""

from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import requests

for _p in Path(__file__).resolve().parents:
    if (_p / "src").is_dir():
        if str(_p / "src") not in sys.path:
            sys.path.insert(0, str(_p / "src"))
        break

from calm_signal.providers.cas_import import infer_category_and_tri, make_short_name  # noqa: E402
from calm_signal.web_api.http import get_query_params, send_error_json, send_json  # noqa: E402

MFAPI_SEARCH_URL = "https://api.mfapi.in/mf/search"


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        qs = get_query_params(self)
        q = (qs.get("q") or "").strip()
        if len(q) < 2 or len(q) > 80:
            send_error_json(self, 400, "INVALID_QUERY", "Search query must be between 2 and 80 characters.")
            return
        try:
            resp = requests.get(MFAPI_SEARCH_URL, params={"q": q}, timeout=(5, 12))
            resp.raise_for_status()
            raw = resp.json()
            if not isinstance(raw, list):
                raw = []

            # Prefer Direct Growth plans at top
            def _rank(item: dict) -> tuple[int, int]:
                nm = str(item.get("schemeName") or "").lower()
                return (0 if ("direct" in nm and "growth" in nm) else (1 if "direct" in nm else 2), len(nm))

            sorted_items = sorted(raw, key=_rank)[:20]
            results = []
            for item in sorted_items:
                code = str(item.get("schemeCode") or "").strip()
                name = str(item.get("schemeName") or "").strip()
                if not code or not name:
                    continue
                cat, tri = infer_category_and_tri(name)
                results.append(
                    {
                        "scheme_code": code,
                        "scheme_name": name,
                        "short_name": make_short_name(name),
                        "category": cat,
                        "tri_proxy": tri,
                    }
                )
            send_json(self, 200, {"query": q, "results": results})
        except Exception as exc:
            send_error_json(self, 502, "SCHEME_SEARCH_FAILED", f"Unable to search AMFI schemes: {exc}")
