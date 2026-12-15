"""Multi-user Web API, DB binding, WebAuthn/Recovery, CAS/CSV FIFO import, and stranger-portfolio tests."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from calm_signal.analytics.daily import build_daily_pulse
from calm_signal.analytics.weekly import build_weekly_deepdive
from calm_signal.explainer.advisor import build_explanations, verify_explanation_grounding
from calm_signal.ledger.sip_ledger import sync_autonomous_sips
from calm_signal.providers.cas_import import (
    RasterizedPdfError,
    parse_broker_csv_text,
    parse_cas_pdf_bytes,
    parse_navall_isin_directory,
    resolve_imported_schemes,
)
from calm_signal.settings import CONFIG_DIR
from calm_signal.web_api.auth import (
    generate_recovery_code,
    get_rp_context,
    hash_recovery_code,
    verify_recovery_code,
)
from calm_signal.web_api.crypto import (
    decrypt_secret,
    encrypt_secret,
    generate_pkce_pair,
    sign_token,
    verify_token,
)
from calm_signal.web_api.db import bind_dollar_params_to_psycopg
from calm_signal.web_api.pipeline_runner import acquire_sync_job


def test_bind_dollar_params_handles_repeats_and_literals() -> None:
    sql = "SELECT '$1' AS lit, NOW() - ($2 || ' s')::INTERVAL WHERE id = $1 AND age > $2"
    pg_sql, args = bind_dollar_params_to_psycopg(sql, ["usr_1", 60])
    assert pg_sql == "SELECT '$1' AS lit, NOW() - (%s || ' s')::INTERVAL WHERE id = %s AND age > %s"
    assert args == (60, "usr_1", 60)

    with pytest.raises(ValueError, match="Missing SQL parameter"):
        bind_dollar_params_to_psycopg("SELECT $2", ["only_one"])


def test_crypto_encryption_tokens_and_recovery_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", "test-aes-key-material-32bytes")
    monkeypatch.setenv("SESSION_SECRET", "test-hmac-secret-key")

    ct = encrypt_secret("refresh_tok_secret_123")
    assert ct.startswith("v1:")
    assert decrypt_secret(ct) == "refresh_tok_secret_123"

    tok = sign_token({"uid": "u1", "email": "a@example.com"}, ttl_sec=60)
    assert verify_token(tok)["uid"] == "u1"
    assert verify_token(tok + "tamper") is None

    ver, chal = generate_pkce_pair()
    assert len(ver) >= 32 and len(chal) >= 32

    code = generate_recovery_code()
    rec_hash = hash_recovery_code(code)
    assert verify_recovery_code(code, rec_hash) is True
    assert verify_recovery_code(code.lower().replace("-", ""), rec_hash) is True
    assert verify_recovery_code("WRONG-CODE-1234", rec_hash) is False

    rp_id, origin = get_rp_context("dhyaando-paisa.vercel.app", "https")
    assert rp_id == "dhyaando-paisa.vercel.app"
    assert origin == "https://dhyaando-paisa.vercel.app"


def test_cas_rasterized_pdf_rejected_and_empty_config_isin_fifo_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Print-to-PDF / empty-text PDF rejection
    class _EmptyPage:
        def extract_text(self) -> str:
            return "   "

    class _EmptyReader:
        is_encrypted = False
        pages = [_EmptyPage()]

    with patch("calm_signal.providers.cas_import.PdfReader", return_value=_EmptyReader()):
        with pytest.raises(RasterizedPdfError, match="Print-to-PDF"):
            parse_cas_pdf_bytes(b"%PDF-1.4", "", {})

    # 2. CSV with foreign ISIN + Redemption FIFO + empty config_json -> auto-resolved via NAVAll directory
    navall_txt = (
        "Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date\n"
        "122639;INF879O01027;-;Parag Parikh Flexi Cap Fund - Direct Plan - Growth;85.1200;10-Dec-2026\n"
    )
    directory = parse_navall_isin_directory(navall_txt)
    assert directory["INF879O01027"]["scheme_code"] == "122639"

    csv_text = (
        "date,isin,scheme_name,type,units,nav,amount\n"
        "2026-01-05,INF879O01027,Parag Parikh Flexi Cap Direct Growth,Purchase,25.0000,80.00,2000.00\n"
        "2026-02-05,INF879O01027,Parag Parikh Flexi Cap Direct Growth,Purchase,24.0000,83.33,2000.00\n"
        "2026-03-10,INF879O01027,Parag Parikh Flexi Cap Direct Growth,Redemption,10.0000,84.00,840.00\n"
    )
    parsed = parse_broker_csv_text(csv_text, config_json={})
    resolved = resolve_imported_schemes(parsed, navall_directory=directory)
    assert resolved["redemptions_applied"] == 1
    assert len(resolved["lots"]) == 2
    assert round(sum(lot["units"] for lot in resolved["lots"]), 4) == 39.0
    assert resolved["suggested_funds"][0]["scheme_code"] == "122639"
    assert resolved["suggested_funds"][0]["category"] == "Flexi Cap"
    assert resolved["suggested_funds"][0]["tri_proxy"] == "147666"
    assert resolved["suggested_funds"][0]["target_corpus_pct"] == 100.0


def test_stranger_portfolio_personalized_insights_have_zero_hardcoded_leaks() -> None:
    """A new user with custom fund, goal ₹5,00,000, and 60M horizon gets zero personal hardcodes."""
    dates = pd.date_range("2022-01-01", "2026-12-10", freq="B")
    rng = np.random.default_rng(314)
    amfi = {}
    for code in ("122639", "120716", "147666", "147622", "147623"):
        amfi[code] = pd.Series(100.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.008, len(dates))), index=dates)

    stranger_cfg = {
        "goal": {"target_corpus_inr": 500000, "horizon_months": 60, "smallcap_esg_cap_pct": 25.0},
        "alerts": {"daily_drop_watch_pct": -1.5, "drawdown_watch_pct": -10.0, "drawdown_review_pct": -20.0},
        "funds": [
            {
                "scheme_code": "122639",
                "short_name": "Parag Parikh Flexi",
                "full_name": "Parag Parikh Flexi Cap Fund Direct Growth",
                "category": "Flexi Cap",
                "monthly_sip_inr": 5000,
                "sip_day": 15,
                "active": True,
                "status": "active",
                "target_corpus_pct": 100.0,
                "tri_proxy": "147666",
            }
        ],
    }
    seed_ledger = {
        "schema_version": "1.0",
        "holdings": {
            "122639": {
                "scheme_code": "122639",
                "short_name": "Parag Parikh Flexi",
                "category": "Flexi Cap",
                "monthly_sip_inr": 5000,
                "sip_day": 15,
                "active": True,
                "status": "active",
                "start_date": "2025-06-15",
                "lots": [],
            }
        },
    }
    synced, events = sync_autonomous_sips(seed_ledger, amfi, as_of_date=dates[-1].date())
    assert len(events) >= 12  # Backfilled from start_date!

    qual_meta = json.loads((CONFIG_DIR / "qual_meta.json").read_text())
    pulse = build_daily_pulse(synced, amfi, {}, stranger_cfg)
    weekly = build_weekly_deepdive(pulse, synced, amfi, qual_meta, stranger_cfg)
    exp, _ = build_explanations(pulse, weekly, {"items": []}, mode="weekly", config=stranger_cfg)

    serialized = json.dumps({"weekly": weekly, "exp": exp})
    assert "145206" not in serialized
    assert "Tata Small Cap" not in serialized
    assert "30.49" not in serialized
    assert "1,36,000" not in serialized
    assert "15th-of-month" in exp["entries"]["exp_daily_move"]["simple_essay"]
    assert "500,000" in exp["entries"]["exp_goal_cone"]["title"]
    assert "exp_frozen_recovery" in exp["entries"]
    assert "exp_tata_recovery" not in exp["entries"]
    boot_stats = weekly["statistical_suite"]["goal_cone"]["bootstrap"]
    assert verify_explanation_grounding(
        exp["entries"]["exp_goal_cone"]["simple_essay"],
        json.dumps({
            "target": 500000,
            "horizon_months": 60,
            "current": pulse["portfolio"]["current"],
            "sip": 5000,
            "p25": boot_stats.get("p25_inr"),
            "med": boot_stats.get("median_inr"),
            "p75": boot_stats.get("p75_inr"),
        }),
        min_words=40,
    )


def test_sync_job_lock_and_api_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret-abc")
    monkeypatch.setenv("CRON_SECRET", "cron-secret-xyz")

    queries: list[tuple[str, list[Any]]] = []

    class _FakeDB:
        transport = "psycopg"

        def ensure_schema(self) -> None:
            return None

        def query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
            queries.append((sql, list(params or [])))
            if "SELECT job_id FROM sync_jobs" in sql:
                return [{"job_id": "job_existing_123"}]
            return []

    job_id, should_exec = acquire_sync_job(_FakeDB(), "usr_1")  # type: ignore[arg-type]
    assert job_id == "job_existing_123"
    assert should_exec is False

    # Verify CSRF, rewrite routing & Cron auth on unified api/index.py handler
    from calm_signal.web_api.router import resolve_route_and_params

    assert resolve_route_and_params("/api/index?__route=data&kind=daily_pulse") == (
        "/api/data",
        {"kind": "daily_pulse"},
    )
    assert resolve_route_and_params("/api/schemes/search?q=icici") == (
        "/api/schemes/search",
        {"q": "icici"},
    )

    repo_root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("api_index", repo_root / "api/index.py")
    assert spec and spec.loader
    index_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(index_mod)

    def _invoke(handler_cls: type, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> tuple[int, dict[str, Any]]:
        sent: dict[str, Any] = {"status": 0, "headers": [], "buf": io.BytesIO()}
        inst = handler_cls.__new__(handler_cls)
        inst.path = path
        inst.headers = headers
        inst.rfile = io.BytesIO(body)
        inst.wfile = sent["buf"]
        inst.client_address = ("127.0.0.1", 12345)
        inst.send_response = lambda code: sent.__setitem__("status", code)
        inst.send_header = lambda k, v: sent["headers"].append((k, v))
        inst.end_headers = lambda: None
        getattr(inst, f"do_{method}")()
        raw = sent["buf"].getvalue().decode("utf-8")
        return sent["status"], json.loads(raw) if raw else {}

    tok = sign_token({"uid": "u1", "email": "u1@example.com", "name": "U1"}, ttl_sec=60)
    st_csrf, body_csrf = _invoke(
        index_mod.handler,
        "POST",
        "/api/index?__route=portfolio",
        {"Host": "dhyaando-paisa.vercel.app", "Origin": "https://evil.example", "Cookie": f"dp_session={tok}", "Content-Length": "2"},
        b"{}",
    )
    assert st_csrf == 403 and body_csrf["error_code"] == "CSRF_BLOCKED"

    st_cron, body_cron = _invoke(
        index_mod.handler,
        "GET",
        "/api/index?__route=cron/daily",
        {"Host": "dhyaando-paisa.vercel.app", "Authorization": "Bearer wrong-secret"},
    )
    assert st_cron == 401 and body_cron["error_code"] == "CRON_UNAUTHORIZED"
