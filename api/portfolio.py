"""GET/POST/DELETE /api/portfolio — manage user's multi-tenant config, lots, or 1-click wipe."""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

for _p in Path(__file__).resolve().parents:
    if (_p / "src").is_dir():
        if str(_p / "src") not in sys.path:
            sys.path.insert(0, str(_p / "src"))
        break

from calm_signal.providers.cas_import import infer_category_and_tri, make_short_name  # noqa: E402
from calm_signal.providers.gmail_sync import merge_events_into_ledger  # noqa: E402
from calm_signal.settings import ist_today_date  # noqa: E402
from calm_signal.web_api import api_utils as boot  # noqa: E402
from calm_signal.web_api.auth import clear_session_cookie  # noqa: E402
from calm_signal.web_api.db import serialize_jsonb  # noqa: E402
from calm_signal.web_api.http import (  # noqa: E402
    is_https_request,
    read_json_body,
    send_error_json,
    send_json,
)


def _normalize_portfolio_payload(
    body: dict[str, Any],
    existing_ledger: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_funds = body.get("funds")
    if not isinstance(raw_funds, list) or not raw_funds:
        raise ValueError("Please add at least one mutual fund scheme to your portfolio.")

    clean_funds: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for item in raw_funds:
        if not isinstance(item, dict):
            continue
        code = str(item.get("scheme_code") or "").strip()
        if not code or not code.isdigit() or code in seen_codes:
            continue
        seen_codes.add(code)
        full_name = str(item.get("full_name") or item.get("scheme_name") or f"Scheme {code}").strip()[:160]
        inferred_cat, inferred_tri = infer_category_and_tri(full_name)
        short_name = str(item.get("short_name") or make_short_name(full_name)).strip()[:60]
        category = str(item.get("category") or inferred_cat).strip()[:40]
        tri_proxy = str(item.get("tri_proxy") or inferred_tri).strip()
        active = bool(item.get("active", True))
        status = str(item.get("status") or ("active" if active else "frozen")).strip().lower()
        if status == "frozen":
            active = False
        sip_amt = max(0.0, round(float(item.get("monthly_sip_inr") or 0.0), 2))
        sip_day = max(1, min(28, int(item.get("sip_day") or 5)))
        target_pct = max(0.0, min(100.0, round(float(item.get("target_corpus_pct") or 0.0), 2)))
        entry: dict[str, Any] = {
            "scheme_code": code,
            "short_name": short_name,
            "full_name": full_name,
            "category": category,
            "monthly_sip_inr": sip_amt,
            "sip_day": sip_day,
            "active": active,
            "status": "active" if active else "frozen",
            "target_corpus_pct": target_pct,
            "tri_proxy": tri_proxy,
        }
        if item.get("isin"):
            entry["isin"] = str(item["isin"]).strip().upper()[:16]
        if item.get("start_date"):
            entry["start_date"] = str(item["start_date"]).strip()[:10]
        clean_funds.append(entry)

    if not clean_funds:
        raise ValueError("No valid AMFI scheme codes found in funds list.")

    # Auto-balance target weights if all zero
    if sum(f["target_corpus_pct"] for f in clean_funds) <= 0:
        eq = round(100.0 / len(clean_funds), 1)
        for f in clean_funds:
            f["target_corpus_pct"] = eq
        clean_funds[0]["target_corpus_pct"] = round(100.0 - eq * (len(clean_funds) - 1), 1)

    goal_in = body.get("goal") if isinstance(body.get("goal"), dict) else {}
    target_corpus = max(1000.0, round(float(goal_in.get("target_corpus_inr") or 100000.0), 2))
    horizon_months = max(6, min(360, int(goal_in.get("horizon_months") or 36)))
    sc_cap = max(0.0, min(100.0, round(float(goal_in.get("smallcap_esg_cap_pct") or 30.0), 1)))
    monthly_total = round(sum(f["monthly_sip_inr"] for f in clean_funds if f["active"]), 2)

    config_json = {
        "currency": "₹",
        "snapshot_date": ist_today_date().isoformat(),
        "target_horizon_years": f"{max(1, round(horizon_months / 12))}",
        "goal": {
            "target_corpus_inr": target_corpus,
            "horizon_months": horizon_months,
            "monthly_sip_target": monthly_total,
            "smallcap_esg_cap_pct": sc_cap,
            "risk_free_rate_ann": 0.067,
        },
        "alerts": {
            "daily_drop_watch_pct": -1.5,
            "drawdown_watch_pct": -10.0,
            "drawdown_review_pct": -20.0,
            "lag_1y_vs_nifty_review_pct": -8.0,
            "qual_meta_stale_days": 100,
        },
        "benchmarks": [
            {"scheme_code": "120716", "short_name": "Nifty 50 TRI Proxy", "role": "broad_benchmark"},
            {"scheme_code": "147666", "short_name": "Nifty 100 TRI Proxy", "role": "large_cap_benchmark"},
            {"scheme_code": "147622", "short_name": "Midcap 150 TRI Proxy", "role": "mid_cap_benchmark"},
            {"scheme_code": "147623", "short_name": "Smallcap 250 TRI Proxy", "role": "small_cap_benchmark"},
        ],
        "funds": clean_funds,
    }

    replace = bool(body.get("replace", True))
    base_ledger = (
        {"schema_version": "1.0", "holdings": {}}
        if (replace or not isinstance(existing_ledger, dict))
        else existing_ledger
    )
    lots_in = body.get("lots") if isinstance(body.get("lots"), list) else []
    ledger_json, _, _ = merge_events_into_ledger(base_ledger, lots_in, provenance="cas_verified")

    holdings = ledger_json.setdefault("holdings", {})
    for f in clean_funds:
        h = holdings.setdefault(f["scheme_code"], {"scheme_code": f["scheme_code"], "lots": []})
        h["short_name"] = f["short_name"]
        h["category"] = f["category"]
        h["monthly_sip_inr"] = f["monthly_sip_inr"]
        h["sip_day"] = f["sip_day"]
        h["active"] = f["active"]
        h["status"] = f["status"]
        if f.get("start_date"):
            h["start_date"] = f["start_date"]
        h["installments"] = len(h.get("lots", []))

    return config_json, ledger_json


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        user = boot.require_session(self, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            uid = user["uid"]
            rows = db.query(
                "SELECT config_json, ledger_seed_json, updated_at FROM user_portfolios WHERE user_id = $1",
                [uid],
            )
            creds = db.query(
                "SELECT id, device_name, created_at FROM user_credentials WHERE user_id = $1 ORDER BY created_at ASC",
                [uid],
            )
            conns = db.query(
                "SELECT provider, account_email, status, last_synced_at FROM user_connections WHERE user_id = $1",
                [uid],
            )
            if not rows:
                send_json(
                    self,
                    200,
                    {
                        "has_portfolio": False,
                        "config": None,
                        "lot_counts": {},
                        "credentials": [{k: str(v) for k, v in c.items()} for c in creds],
                        "connections": [{k: str(v) if v is not None else None for k, v in c.items()} for c in conns],
                    },
                )
                return

            cfg = rows[0]["config_json"]
            led = rows[0]["ledger_seed_json"]
            if isinstance(cfg, str):
                cfg = json.loads(cfg)
            if isinstance(led, str):
                led = json.loads(led)
            lot_counts = {
                code: len(h.get("lots", []))
                for code, h in (led or {}).get("holdings", {}).items()
            }
            send_json(
                self,
                200,
                {
                    "has_portfolio": True,
                    "config": cfg,
                    "lot_counts": lot_counts,
                    "updated_at": str(rows[0]["updated_at"]),
                    "credentials": [{k: str(v) for k, v in c.items()} for c in creds],
                    "connections": [{k: str(v) if v is not None else None for k, v in c.items()} for c in conns],
                },
            )
        except Exception as exc:
            send_error_json(self, 500, "PORTFOLIO_LOAD_FAILED", str(exc)[:200])

    def do_POST(self) -> None:
        user = boot.require_session(self, check_csrf=True)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(self, db, "portfolio_save", max_hits=20, window_sec=60):
                return
            uid = user["uid"]
            body = read_json_body(self)
            existing_rows = db.query("SELECT ledger_seed_json FROM user_portfolios WHERE user_id = $1", [uid])
            existing_ledger = existing_rows[0]["ledger_seed_json"] if existing_rows else None
            if isinstance(existing_ledger, str):
                existing_ledger = json.loads(existing_ledger)

            config_json, ledger_json = _normalize_portfolio_payload(body, existing_ledger)
            db.query(
                """
                INSERT INTO user_portfolios (user_id, config_json, ledger_seed_json, updated_at)
                VALUES ($1, $2::jsonb, $3::jsonb, NOW())
                ON CONFLICT (user_id) DO UPDATE SET
                  config_json = $2::jsonb,
                  ledger_seed_json = $3::jsonb,
                  updated_at = NOW()
                """,
                [uid, serialize_jsonb(config_json), serialize_jsonb(ledger_json)],
            )
            send_json(
                self,
                200,
                {
                    "ok": True,
                    "funds_count": len(config_json["funds"]),
                    "total_lots": sum(len(h.get("lots", [])) for h in ledger_json["holdings"].values()),
                },
            )
        except ValueError as exc:
            send_error_json(self, 400, "INVALID_PORTFOLIO", str(exc))
        except Exception as exc:
            send_error_json(self, 500, "PORTFOLIO_SAVE_FAILED", str(exc)[:200])

    def do_DELETE(self) -> None:
        user = boot.require_session(self, check_csrf=True)
        if not user:
            return
        try:
            db = boot.get_db()
            uid = user["uid"]
            body = read_json_body(self)
            delete_account = bool(body.get("delete_account", False))
            if delete_account:
                db.query("DELETE FROM users WHERE id = $1", [uid])
                cookie = clear_session_cookie(secure=is_https_request(self))
                send_json(self, 200, {"ok": True, "wiped": "account"}, extra_headers=[("Set-Cookie", cookie)])
            else:
                db.query("DELETE FROM user_snapshots WHERE user_id = $1", [uid])
                db.query("DELETE FROM sync_jobs WHERE user_id = $1", [uid])
                db.query("DELETE FROM user_connections WHERE user_id = $1", [uid])
                db.query("DELETE FROM user_portfolios WHERE user_id = $1", [uid])
                send_json(self, 200, {"ok": True, "wiped": "portfolio"})
        except Exception as exc:
            send_error_json(self, 500, "WIPE_FAILED", str(exc)[:200])
