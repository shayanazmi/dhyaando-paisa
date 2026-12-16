"""Unified HTTP router for Vercel Python Serverless (`api/index.py`) — keeps Hobby function count = 1."""

from __future__ import annotations

import base64
import json
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

from calm_signal.providers.cas_import import (
    RasterizedPdfError,
    WrongCasPasswordError,
    deduplicate_lots,
    infer_category_and_tri,
    make_short_name,
    parse_broker_csv_text,
    parse_cas_pdf_bytes,
    parse_scheme_plan_option,
    resolve_imported_schemes,
)
from calm_signal.providers.gmail_sync import (
    build_scheme_matchers,
    merge_events_into_ledger,
    parse_allotment_email_text,
)
from calm_signal.settings import ist_today_date
from calm_signal.web_api import api_utils as boot
from calm_signal.web_api.auth import (
    begin_passkey_login,
    begin_passkey_registration,
    build_google_auth_redirect,
    clear_session_cookie,
    finish_passkey_login,
    finish_passkey_registration,
    get_auth_providers,
    get_rp_context,
    handle_google_callback,
    issue_session_cookie,
    recover_account_with_code,
)
from calm_signal.web_api.crypto import OAUTH_STATE_COOKIE_NAME, build_cookie_header
from calm_signal.web_api.db import serialize_jsonb
from calm_signal.web_api.http import (
    get_cookie,
    get_session_user,
    is_https_request,
    read_json_body,
    send_error_json,
    send_json,
    send_redirect,
)
from calm_signal.web_api.pipeline_runner import acquire_sync_job, run_scheduled_fanout, run_user_sync

ALLOWED_SNAPSHOT_KINDS = {"daily_pulse", "history_series", "weekly_deepdive", "news", "explanations", "health"}
MAX_IMPORT_BYTES = 4_194_304
MFAPI_SEARCH_URL = "https://api.mfapi.in/mf/search"


def resolve_route_and_params(path: str) -> tuple[str, dict[str, str]]:
    """Resolve `/api/...` route cleanly across direct paths and Vercel `?__route=...` rewrites."""
    parsed = urlparse(path)
    qs = parse_qs(parsed.query)
    override = (qs.get("__route") or [None])[0]
    params = {k: v[0] for k, v in qs.items() if v and k != "__route"}
    if override is not None:
        clean = override.strip("/")
        return (f"/api/{clean}" if clean else "/api"), params
    return parsed.path.rstrip("/") or "/", params


def _normalize_portfolio_payload(
    body: dict[str, Any],
    existing_ledger: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_funds = body.get("funds")
    if not isinstance(raw_funds, list) or not raw_funds:
        raise ValueError("Please add at least one mutual fund scheme to your portfolio.")

    clean_funds: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    snapshots_by_key: dict[str, dict[str, Any]] = {}
    for item in raw_funds:
        if not isinstance(item, dict):
            continue
        code = str(item.get("scheme_code") or "").strip()
        if not code or not code.isdigit():
            continue
        folio_ref = str(item.get("folio_ref") or "").strip()[:24]
        holding_mode = str(item.get("holding_mode") or "soa").strip().lower()
        if holding_mode not in ("soa", "demat"):
            holding_mode = "soa"
        pos_key = str(item.get("position_key") or "").strip()
        if not pos_key:
            pos_key = f"{code}::{folio_ref or holding_mode}" if (folio_ref or holding_mode == "demat") else code
        if pos_key in seen_keys:
            continue
        seen_keys.add(pos_key)

        full_name = str(item.get("full_name") or item.get("scheme_name") or f"Scheme {code}").strip()[:160]
        plan, option = parse_scheme_plan_option(full_name)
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
            "position_key": pos_key,
            "scheme_code": code,
            "folio_ref": folio_ref,
            "holding_mode": holding_mode,
            "plan": str(item.get("plan") or plan),
            "option": str(item.get("option") or option),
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

        snap_in = item.get("opening_snapshot")
        if isinstance(snap_in, dict) and (snap_in.get("units") is not None or snap_in.get("value_inr") is not None):
            snap_units = round(float(snap_in["units"]), 4) if snap_in.get("units") is not None else None
            snap_val = round(float(snap_in["value_inr"]), 2) if snap_in.get("value_inr") is not None else None
            snap_cost = round(float(snap_in["cost_inr"]), 2) if snap_in.get("cost_inr") is not None else None
            snapshots_by_key[pos_key] = {
                "units": snap_units,
                "value_inr": snap_val,
                "cost_inr": snap_cost,
                "as_of_date": str(snap_in.get("as_of_date") or ist_today_date().isoformat())[:10],
                "source": str(snap_in.get("source") or "manual"),
                "units_estimated": bool(snap_in.get("units_estimated", snap_units is None)),
                "derived_nav": snap_in.get("derived_nav"),
                "derived_nav_date": snap_in.get("derived_nav_date"),
            }

    if not clean_funds:
        raise ValueError("No valid AMFI scheme codes found in funds list.")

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
        pk = f["position_key"]
        h = holdings.setdefault(pk, {"scheme_code": f["scheme_code"], "lots": []})
        h["scheme_code"] = f["scheme_code"]
        h["folio_ref"] = f.get("folio_ref", "")
        h["holding_mode"] = f.get("holding_mode", "soa")
        h["short_name"] = f["short_name"]
        h["category"] = f["category"]
        h["monthly_sip_inr"] = f["monthly_sip_inr"]
        h["sip_day"] = f["sip_day"]
        h["active"] = f["active"]
        h["status"] = f["status"]
        if pk in snapshots_by_key:
            h["opening_snapshot"] = snapshots_by_key[pk]
        if f.get("start_date"):
            h["start_date"] = f["start_date"]
        h["installments"] = len(h.get("lots", []))

    return config_json, ledger_json


def dispatch_request(handler: BaseHTTPRequestHandler, method: str) -> None:
    """Dispatch all `/api/*` endpoints from a single Vercel Python serverless function."""
    route, qs = resolve_route_and_params(handler.path)

    if method == "GET":
        _handle_get(handler, route, qs)
    elif method == "POST":
        _handle_post(handler, route)
    elif method == "DELETE":
        _handle_delete(handler, route)
    else:
        send_error_json(handler, 405, "METHOD_NOT_ALLOWED", f"Unsupported method {method}")


def _handle_get(handler: BaseHTTPRequestHandler, route: str, qs: dict[str, str]) -> None:
    if route == "/api/health":
        try:
            db = boot.get_db()
            db.query("SELECT 1 AS ok")
            send_json(handler, 200, {"status": "ok", "db": "connected", "transport": db.transport, "providers": get_auth_providers()})
        except Exception as exc:
            send_json(handler, 503, {"status": "degraded", "db": "unavailable", "detail": str(exc)[:200], "providers": get_auth_providers()})
        return

    if route == "/api/auth/me":
        providers = get_auth_providers()
        user = get_session_user(handler)
        if not user or not user.get("uid"):
            send_json(handler, 200, {"authenticated": False, "providers": providers})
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
            g_rows = db.query("SELECT status FROM user_connections WHERE user_id = $1 AND provider = 'google_gmail' LIMIT 1", [uid])
            gmail_connected = bool(g_rows and g_rows[0].get("status") == "active")
            c_rows = db.query("SELECT COUNT(*) AS cnt FROM user_credentials WHERE user_id = $1", [uid])
            cred_count = int(c_rows[0]["cnt"]) if c_rows else 0
        except Exception:
            pass
        send_json(handler, 200, {
            "authenticated": True,
            "user": {"id": uid, "email": user.get("email"), "name": user.get("name")},
            "providers": providers,
            "has_portfolio": has_portfolio,
            "has_snapshots": has_snapshots,
            "gmail_connected": gmail_connected,
            "credentials_count": cred_count,
        })
        return

    if route == "/api/auth/google/start":
        try:
            _, origin = get_rp_context(handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host"), handler.headers.get("X-Forwarded-Proto"))
            url, cookie_hdr = build_google_auth_redirect(origin, mode="login", secure=is_https_request(handler))
            send_redirect(handler, url, extra_headers=[("Set-Cookie", cookie_hdr)])
        except RuntimeError as exc:
            send_error_json(handler, 501, "GOOGLE_NOT_CONFIGURED", str(exc))
        return

    if route == "/api/auth/google/gmail_connect":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            _, origin = get_rp_context(handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host"), handler.headers.get("X-Forwarded-Proto"))
            url, cookie_hdr = build_google_auth_redirect(origin, mode="gmail_connect", user_id=user["uid"], secure=is_https_request(handler))
            send_redirect(handler, url, extra_headers=[("Set-Cookie", cookie_hdr)])
        except RuntimeError as exc:
            send_error_json(handler, 501, "GMAIL_NOT_CONFIGURED", str(exc))
        return

    if route == "/api/auth/google/callback":
        try:
            code = qs.get("code") or ""
            state = qs.get("state") or ""
            if not code or not state:
                raise ValueError("Missing OAuth code or state parameter.")
            db = boot.get_db()
            user_row = handle_google_callback(db, code=code, state=state, state_cookie=get_cookie(handler, OAUTH_STATE_COOKIE_NAME))
            https = is_https_request(handler)
            send_redirect(handler, "/", extra_headers=[
                ("Set-Cookie", issue_session_cookie(user_row, secure=https)),
                ("Set-Cookie", build_cookie_header(OAUTH_STATE_COOKIE_NAME, "", max_age=0, secure=https)),
            ])
        except ValueError as exc:
            send_error_json(handler, 400, "OAUTH_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "OAUTH_FAILED", str(exc)[:200])
        return

    if route == "/api/schemes/search":
        q = (qs.get("q") or "").strip()
        if len(q) < 2 or len(q) > 80:
            send_error_json(handler, 400, "INVALID_QUERY", "Search query must be between 2 and 80 characters.")
            return
        try:
            resp = requests.get(MFAPI_SEARCH_URL, params={"q": q}, timeout=(5, 12))
            resp.raise_for_status()
            raw = resp.json() if isinstance(resp.json(), list) else []

            def _rank(item: dict[str, Any]) -> tuple[int, int]:
                nm = str(item.get("schemeName") or "").lower()
                return (0 if ("direct" in nm and "growth" in nm) else (1 if "direct" in nm else 2), len(nm))

            results = []
            for item in sorted(raw, key=_rank)[:20]:
                code = str(item.get("schemeCode") or "").strip()
                name = str(item.get("schemeName") or "").strip()
                if not code or not name:
                    continue
                cat, tri = infer_category_and_tri(name)
                plan, option = parse_scheme_plan_option(name)
                results.append({
                    "scheme_code": code,
                    "scheme_name": name,
                    "short_name": make_short_name(name),
                    "plan": plan,
                    "option": option,
                    "category": cat,
                    "tri_proxy": tri,
                })
            send_json(handler, 200, {"query": q, "results": results})
        except Exception as exc:
            send_error_json(handler, 502, "SCHEME_SEARCH_FAILED", f"Unable to search AMFI schemes: {exc}")
        return

    if route == "/api/portfolio":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            uid = user["uid"]
            rows = db.query("SELECT config_json, ledger_seed_json, updated_at FROM user_portfolios WHERE user_id = $1", [uid])
            creds = db.query("SELECT id, device_name, created_at FROM user_credentials WHERE user_id = $1 ORDER BY created_at ASC", [uid])
            conns = db.query("SELECT provider, account_email, status, last_synced_at FROM user_connections WHERE user_id = $1", [uid])
            if not rows:
                send_json(handler, 200, {
                    "has_portfolio": False,
                    "config": None,
                    "lot_counts": {},
                    "credentials": [{k: str(v) for k, v in c.items()} for c in creds],
                    "connections": [{k: str(v) if v is not None else None for k, v in c.items()} for c in conns],
                })
                return
            cfg = json.loads(rows[0]["config_json"]) if isinstance(rows[0]["config_json"], str) else rows[0]["config_json"]
            led = json.loads(rows[0]["ledger_seed_json"]) if isinstance(rows[0]["ledger_seed_json"], str) else rows[0]["ledger_seed_json"]
            lot_counts = {code: len(h.get("lots", [])) for code, h in (led or {}).get("holdings", {}).items()}
            send_json(handler, 200, {
                "has_portfolio": True,
                "config": cfg,
                "lot_counts": lot_counts,
                "updated_at": str(rows[0]["updated_at"]),
                "credentials": [{k: str(v) for k, v in c.items()} for c in creds],
                "connections": [{k: str(v) if v is not None else None for k, v in c.items()} for c in conns],
            })
        except Exception as exc:
            send_error_json(handler, 500, "PORTFOLIO_LOAD_FAILED", str(exc)[:200])
        return

    if route == "/api/sync/status":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            job_id = (qs.get("job_id") or "").strip()
            if job_id:
                rows = db.query("SELECT job_id, status, stage, error_code, error_detail, created_at, finished_at FROM sync_jobs WHERE job_id = $1 AND user_id = $2", [job_id, user["uid"]])
            else:
                rows = db.query("SELECT job_id, status, stage, error_code, error_detail, created_at, finished_at FROM sync_jobs WHERE user_id = $1 ORDER BY created_at DESC LIMIT 1", [user["uid"]])
            if not rows:
                send_json(handler, 200, {"status": "none"})
                return
            send_json(handler, 200, {k: (str(v) if v is not None and k.endswith("_at") else v) for k, v in rows[0].items()})
        except Exception as exc:
            send_error_json(handler, 500, "SYNC_STATUS_FAILED", str(exc)[:200])
        return

    if route == "/api/data":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        kind = (qs.get("kind") or "").strip()
        if kind not in ALLOWED_SNAPSHOT_KINDS:
            send_error_json(handler, 400, "INVALID_KIND", f"Snapshot kind must be one of {sorted(ALLOWED_SNAPSHOT_KINDS)}")
            return
        try:
            db = boot.get_db()
            rows = db.query("SELECT payload_json FROM user_snapshots WHERE user_id = $1 AND kind = $2", [user["uid"], kind])
            if not rows:
                send_error_json(handler, 404, "SNAPSHOT_NOT_FOUND", "Snapshot not yet computed for this user.")
                return
            payload = rows[0]["payload_json"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            send_json(handler, 200, payload)
        except Exception as exc:
            send_error_json(handler, 500, "DATA_LOAD_FAILED", str(exc)[:200])
        return

    if route in ("/api/cron/daily", "/api/cron/weekly"):
        if not boot.verify_cron_auth(handler):
            return
        mode = "weekly" if route.endswith("/weekly") else "daily"
        try:
            db = boot.get_db()
            send_json(handler, 200, run_scheduled_fanout(db, mode=mode))
        except Exception as exc:
            send_error_json(handler, 500, "CRON_FAILED", str(exc)[:200])
        return

    send_error_json(handler, 404, "NOT_FOUND", f"Unknown API route: {route}")


def _handle_post(handler: BaseHTTPRequestHandler, route: str) -> None:
    if not boot.require_csrf(handler):
        return

    if route == "/api/auth/logout":
        send_json(handler, 200, {"ok": True}, extra_headers=[("Set-Cookie", clear_session_cookie(secure=is_https_request(handler)))])
        return

    if route == "/api/auth/recover":
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "auth_recover", max_hits=10, window_sec=300):
                return
            body = read_json_body(handler)
            user_row, new_code = recover_account_with_code(db, str(body.get("email") or ""), str(body.get("recovery_code") or ""))
            cookie = issue_session_cookie(user_row, secure=is_https_request(handler))
            send_json(handler, 200, {"ok": True, "user": user_row, "new_recovery_code": new_code}, extra_headers=[("Set-Cookie", cookie)])
        except ValueError as exc:
            send_error_json(handler, 400, "INVALID_RECOVERY", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "RECOVER_FAILED", str(exc)[:200])
        return

    if route == "/api/auth/passkey/register_options":
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "pk_reg_opt", max_hits=20, window_sec=300):
                return
            body = read_json_body(handler)
            session = get_session_user(handler)
            existing_uid = session["uid"] if (session and session.get("uid")) else None
            email = str(session["email"] if existing_uid else (body.get("email") or ""))
            display_name = str(body.get("display_name") or (session.get("name") if session else "") or "")
            rp_id, _ = get_rp_context(handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host"), handler.headers.get("X-Forwarded-Proto"))
            send_json(handler, 200, begin_passkey_registration(db, email=email, display_name=display_name, rp_id=rp_id, existing_user_id=existing_uid))
        except ValueError as exc:
            send_error_json(handler, 400, "PASSKEY_REG_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "PASSKEY_REG_FAILED", str(exc)[:200])
        return

    if route == "/api/auth/passkey/register_verify":
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "pk_reg_ver", max_hits=20, window_sec=300):
                return
            body = read_json_body(handler)
            challenge_id = str(body.get("challenge_id") or "")
            credential = body.get("credential")
            if not challenge_id or not isinstance(credential, dict):
                raise ValueError("Missing passkey challenge_id or credential payload.")
            rp_id, origin = get_rp_context(handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host"), handler.headers.get("X-Forwarded-Proto"))
            user_row, recovery_code = finish_passkey_registration(db, challenge_id=challenge_id, credential_json=credential, device_name=str(body.get("device_name") or "This device"), rp_id=rp_id, expected_origin=origin)
            cookie = issue_session_cookie(user_row, secure=is_https_request(handler))
            send_json(handler, 200, {"ok": True, "user": user_row, "recovery_code": recovery_code}, extra_headers=[("Set-Cookie", cookie)])
        except ValueError as exc:
            send_error_json(handler, 400, "PASSKEY_VERIFY_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "PASSKEY_VERIFY_FAILED", str(exc)[:200])
        return

    if route == "/api/auth/passkey/login_options":
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "pk_log_opt", max_hits=30, window_sec=300):
                return
            body = read_json_body(handler)
            rp_id, _ = get_rp_context(handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host"), handler.headers.get("X-Forwarded-Proto"))
            send_json(handler, 200, begin_passkey_login(db, rp_id=rp_id, email=str(body.get("email") or "").strip() or None))
        except ValueError as exc:
            send_error_json(handler, 400, "PASSKEY_LOGIN_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "PASSKEY_LOGIN_FAILED", str(exc)[:200])
        return

    if route == "/api/auth/passkey/login_verify":
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "pk_log_ver", max_hits=30, window_sec=300):
                return
            body = read_json_body(handler)
            challenge_id = str(body.get("challenge_id") or "")
            credential = body.get("credential")
            if not challenge_id or not isinstance(credential, dict):
                raise ValueError("Missing challenge_id or credential payload.")
            rp_id, origin = get_rp_context(handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host"), handler.headers.get("X-Forwarded-Proto"))
            user_row = finish_passkey_login(db, challenge_id=challenge_id, credential_json=credential, rp_id=rp_id, expected_origin=origin)
            cookie = issue_session_cookie(user_row, secure=is_https_request(handler))
            send_json(handler, 200, {"ok": True, "user": user_row}, extra_headers=[("Set-Cookie", cookie)])
        except ValueError as exc:
            send_error_json(handler, 400, "PASSKEY_AUTH_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "PASSKEY_AUTH_FAILED", str(exc)[:200])
        return

    if route == "/api/portfolio":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "portfolio_save", max_hits=20, window_sec=60):
                return
            uid = user["uid"]
            body = read_json_body(handler)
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
            send_json(handler, 200, {
                "ok": True,
                "funds_count": len(config_json["funds"]),
                "total_lots": sum(len(h.get("lots", [])) for h in ledger_json["holdings"].values()),
            })
        except ValueError as exc:
            send_error_json(handler, 400, "INVALID_PORTFOLIO", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "PORTFOLIO_SAVE_FAILED", str(exc)[:200])
        return

    if route == "/api/portfolio/transactions":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "portfolio_tx", max_hits=30, window_sec=60):
                return
            body = read_json_body(handler)
            pk = str(body.get("position_key") or body.get("scheme_code") or "").strip()
            dt = str(body.get("date") or "")[:10]
            units = round(float(body.get("units") or 0.0), 4)
            amt = round(float(body.get("amount_inr") or 0.0), 2)
            nav = round(float(body.get("nav") or (amt / units if units > 0 and amt > 0 else 0.0)), 4)
            if not pk or not dt or units <= 0:
                raise ValueError("Provide valid position_key, date (YYYY-MM-DD), and positive units.")
            rows = db.query("SELECT ledger_seed_json FROM user_portfolios WHERE user_id = $1", [user["uid"]])
            if not rows:
                raise ValueError("Create a portfolio first before adding transactions.")
            led = json.loads(rows[0]["ledger_seed_json"]) if isinstance(rows[0]["ledger_seed_json"], str) else rows[0]["ledger_seed_json"]
            h = (led.get("holdings") or {}).get(pk)
            if not h:
                raise ValueError(f"Position {pk!r} not found in your portfolio.")
            cand = {
                "tx_id": f"{h.get('scheme_code', pk.split('::')[0])}:{dt}:tx:{uuid.uuid4().hex[:8]}",
                "date": dt,
                "gross_inr": amt if amt > 0 else round(units * nav, 2),
                "net_inr": amt if amt > 0 else round(units * nav, 2),
                "nav": nav if nav > 0 else 1.0,
                "units": units,
                "folio_ref": h.get("folio_ref", ""),
                "provenance": "manual_verified",
            }
            unique, skipped = deduplicate_lots(h.get("lots") or [], [cand])
            if skipped:
                send_json(handler, 200, {"ok": True, "duplicate": True, "added": 0})
                return
            h.setdefault("lots", []).extend(unique)
            h["installments"] = len(h["lots"])
            db.query("UPDATE user_portfolios SET ledger_seed_json = $2::jsonb, updated_at = NOW() WHERE user_id = $1", [user["uid"], serialize_jsonb(led)])
            send_json(handler, 200, {"ok": True, "duplicate": False, "added": 1, "tx_id": unique[0]["tx_id"]})
        except ValueError as exc:
            send_error_json(handler, 400, "TX_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "TX_FAILED", str(exc)[:200])
        return

    if route == "/api/portfolio/reconcile":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "portfolio_reconcile", max_hits=20, window_sec=60):
                return
            body = read_json_body(handler)
            pk = str(body.get("position_key") or body.get("scheme_code") or "").strip()
            obs_units = round(float(body.get("observed_units") or 0.0), 4)
            obs_dt = str(body.get("as_of_date") or ist_today_date().isoformat())[:10]
            if not pk or obs_units < 0:
                raise ValueError("Provide valid position_key and non-negative observed_units.")
            rows = db.query("SELECT ledger_seed_json FROM user_portfolios WHERE user_id = $1", [user["uid"]])
            if not rows:
                raise ValueError("Create a portfolio first before reconciling.")
            led = json.loads(rows[0]["ledger_seed_json"]) if isinstance(rows[0]["ledger_seed_json"], str) else rows[0]["ledger_seed_json"]
            h = (led.get("holdings") or {}).get(pk)
            if not h:
                raise ValueError(f"Position {pk!r} not found in your portfolio.")
            snap = h.get("opening_snapshot")
            snap_u = float(snap["units"]) if isinstance(snap, dict) and snap.get("units") is not None else 0.0
            snap_dt = str(snap.get("as_of_date") or "")[:10] if isinstance(snap, dict) else ""
            lot_u = sum(float(lot_item["units"]) for lot_item in (h.get("lots") or []) if (not snap_dt or str(lot_item.get("date") or "")[:10] > snap_dt))
            tracked = round(snap_u + lot_u, 4)
            delta = round(obs_units - tracked, 4)
            h.setdefault("reconciliation_snapshots", []).append({
                "observed_at": ist_today_date().isoformat(),
                "as_of_date": obs_dt,
                "observed_units": obs_units,
                "tracked_units": tracked,
                "delta_units": delta,
            })
            db.query("UPDATE user_portfolios SET ledger_seed_json = $2::jsonb, updated_at = NOW() WHERE user_id = $1", [user["uid"], serialize_jsonb(led)])
            send_json(handler, 200, {"ok": True, "position_key": pk, "tracked_units": tracked, "observed_units": obs_units, "delta_units": delta})
        except ValueError as exc:
            send_error_json(handler, 400, "RECONCILE_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "RECONCILE_FAILED", str(exc)[:200])
        return

    if route == "/api/portfolio/reminder":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            body = read_json_body(handler)
            pk = str(body.get("position_key") or body.get("scheme_code") or "").strip()
            action = str(body.get("action") or "dismiss").strip().lower()
            rows = db.query("SELECT config_json, ledger_seed_json FROM user_portfolios WHERE user_id = $1", [user["uid"]])
            if not rows:
                raise ValueError("Portfolio not found.")
            cfg = json.loads(rows[0]["config_json"]) if isinstance(rows[0]["config_json"], str) else rows[0]["config_json"]
            led = json.loads(rows[0]["ledger_seed_json"]) if isinstance(rows[0]["ledger_seed_json"], str) else rows[0]["ledger_seed_json"]
            h = (led.get("holdings") or {}).get(pk)
            if not h:
                raise ValueError(f"Position {pk!r} not found.")
            if action == "dismiss":
                h["dismissed_ym"] = str(body.get("ym") or ist_today_date().strftime("%Y-%m"))[:7]
            elif action == "reschedule":
                new_day = max(1, min(28, int(body.get("new_sip_day") or 5)))
                h["sip_day"] = new_day
                for f in cfg.get("funds", []):
                    if (f.get("position_key") or f.get("scheme_code")) == pk:
                        f["sip_day"] = new_day
            db.query("UPDATE user_portfolios SET config_json = $2::jsonb, ledger_seed_json = $3::jsonb, updated_at = NOW() WHERE user_id = $1", [user["uid"], serialize_jsonb(cfg), serialize_jsonb(led)])
            send_json(handler, 200, {"ok": True, "position_key": pk, "action": action})
        except ValueError as exc:
            send_error_json(handler, 400, "REMINDER_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "REMINDER_FAILED", str(exc)[:200])
        return

    if route == "/api/import/cas":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "import_preview", max_hits=20, window_sec=300):
                return
            body = read_json_body(handler, max_bytes=MAX_IMPORT_BYTES)
            kind = str(body.get("kind") or "cas_pdf").strip().lower()
            existing_cfg: dict[str, Any] = {}
            rows = db.query("SELECT config_json FROM user_portfolios WHERE user_id = $1", [user["uid"]])
            if rows and rows[0].get("config_json"):
                existing_cfg = json.loads(rows[0]["config_json"]) if isinstance(rows[0]["config_json"], str) else rows[0]["config_json"]

            if kind == "cas_pdf":
                b64 = str(body.get("pdf_base64") or "").strip()
                if not b64:
                    raise ValueError("Missing CAS PDF file payload.")
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                pdf_bytes = base64.b64decode(b64)
                if len(pdf_bytes) > 3_500_000:
                    raise ValueError("CAS PDF exceeds 3.5 MB limit.")
                parsed = parse_cas_pdf_bytes(pdf_bytes, str(body.get("password") or ""), existing_cfg)
                send_json(handler, 200, resolve_imported_schemes(parsed))
            elif kind == "csv":
                csv_text = str(body.get("csv_text") or "").strip()
                if not csv_text:
                    raise ValueError("CSV text is empty.")
                parsed = parse_broker_csv_text(csv_text, existing_cfg)
                send_json(handler, 200, resolve_imported_schemes(parsed))
            elif kind == "email_text":
                email_text = str(body.get("email_text") or "").strip()
                if not email_text:
                    raise ValueError("Paste allotment or CDSL email text first.")
                isin_map, aliases = build_scheme_matchers(existing_cfg)
                events = parse_allotment_email_text(email_text, str(body.get("email_date") or "2026-01-05")[:10], isin_map, aliases)
                send_json(handler, 200, resolve_imported_schemes({"lots": events, "lot_count": len(events), "redemptions_applied": 0, "warnings": []}))
            else:
                raise ValueError(f"Unsupported import kind: {kind!r}")
        except WrongCasPasswordError as exc:
            send_error_json(handler, 400, "WRONG_CAS_PASSWORD", str(exc))
        except RasterizedPdfError as exc:
            send_error_json(handler, 400, "RASTERIZED_PDF", str(exc))
        except ValueError as exc:
            send_error_json(handler, 400, "IMPORT_ERROR", str(exc))
        except Exception as exc:
            send_error_json(handler, 500, "IMPORT_FAILED", str(exc)[:200])
        return

    if route == "/api/sync":
        user = boot.require_session(handler, check_csrf=False)
        if not user:
            return
        try:
            db = boot.get_db()
            if not boot.enforce_rate_limit(handler, db, "user_sync", max_hits=10, window_sec=300):
                return
            body = read_json_body(handler)
            mode = str(body.get("mode") or "weekly")
            if mode not in ("daily", "weekly"):
                mode = "weekly"
            uid = user["uid"]
            job_id, should_execute = acquire_sync_job(db, uid)
            if not should_execute:
                send_json(handler, 202, {"job_id": job_id, "status": "running", "deduplicated": True})
                return
            result = run_user_sync(db, uid, job_id, mode=mode)
            send_json(handler, 200 if result.get("status") == "completed" else 422, {"job_id": job_id, **result})
        except Exception as exc:
            send_error_json(handler, 500, "SYNC_ERROR", str(exc)[:200])
        return

    send_error_json(handler, 404, "NOT_FOUND", f"Unknown API route: {route}")


def _handle_delete(handler: BaseHTTPRequestHandler, route: str) -> None:
    if route != "/api/portfolio":
        send_error_json(handler, 404, "NOT_FOUND", f"Unknown API route: {route}")
        return
    user = boot.require_session(handler, check_csrf=True)
    if not user:
        return
    try:
        db = boot.get_db()
        uid = user["uid"]
        body = read_json_body(handler)
        if bool(body.get("delete_account", False)):
            db.query("DELETE FROM users WHERE id = $1", [uid])
            cookie = clear_session_cookie(secure=is_https_request(handler))
            send_json(handler, 200, {"ok": True, "wiped": "account"}, extra_headers=[("Set-Cookie", cookie)])
        else:
            db.query("DELETE FROM user_snapshots WHERE user_id = $1", [uid])
            db.query("DELETE FROM sync_jobs WHERE user_id = $1", [uid])
            db.query("DELETE FROM user_connections WHERE user_id = $1", [uid])
            db.query("DELETE FROM user_portfolios WHERE user_id = $1", [uid])
            send_json(handler, 200, {"ok": True, "wiped": "portfolio"})
    except Exception as exc:
        send_error_json(handler, 500, "WIPE_FAILED", str(exc)[:200])
