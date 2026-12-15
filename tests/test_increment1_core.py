"""Increment 1 tests: NAVAll header parsing, holiday SIP accrual, XIRR brackets, JSON strictness, PII scan."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import pandas as pd

from calm_signal.analytics.daily import build_daily_pulse, build_health_snapshot
from calm_signal.analytics.quant_core import solve_xirr_guarded
from calm_signal.ledger.sip_ledger import load_seed_ledger, sync_autonomous_sips
from calm_signal.providers.amfi import parse_navall_text
from calm_signal.settings import CONFIG_DIR, REPO_ROOT
from calm_signal.validators.json_io import atomic_write_json, sanitize_json


def test_navall_header_aware_shifted_columns() -> None:
    """NAVAll.txt parser must resolve columns dynamically even if columns shift order."""
    sample_standard = (
        "Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date\n"
        "120586;INF109K01Z48;-;ICICI Pru Large Cap;125.6400;07-Dec-2026\n"
    )
    res1 = parse_navall_text(sample_standard, {"120586"})
    assert res1["120586"][0] == pd.Timestamp("2026-12-07")
    assert math.isclose(res1["120586"][1], 125.64, rel_tol=1e-6)

    # Shifted columns (Date before NAV and fewer ISIN columns)
    sample_shifted = (
        "Scheme Code;Scheme Name;Date;Net Asset Value\n"
        "118989;HDFC Mid Cap;08-Dec-2026;232.10\n"
    )
    res2 = parse_navall_text(sample_shifted, {"118989"})
    assert res2["118989"][0] == pd.Timestamp("2026-12-08")
    assert math.isclose(res2["118989"][1], 232.10, rel_tol=1e-6)


def test_autonomous_sip_holiday_shift_and_idempotency() -> None:
    """SIP scheduled on a weekend/holiday 5th must allot on first trading NAV >= 5th, idempotently."""
    ledger = load_seed_ledger()
    # Jan 5, 2027 is Tuesday; suppose market holiday on Jan 5 -> first trading day Jan 6, 2027
    dates = pd.to_datetime(["2026-12-07", "2027-01-04", "2027-01-06", "2027-01-07"])
    amfi = {
        "120586": pd.Series([125.0, 126.0, 127.0, 128.0], index=dates),
        "118989": pd.Series([230.0, 231.0, 232.0, 233.0], index=dates),
        "147946": pd.Series([50.0, 51.0, 52.0, 53.0], index=dates),
        "148516": pd.Series([24.0, 24.5, 25.0, 25.5], index=dates),
        "145206": pd.Series([42.0, 42.2, 42.4, 42.6], index=dates),
    }

    synced, events = sync_autonomous_sips(ledger, amfi, as_of_date=date(2027, 1, 7))
    icici_lots = synced["holdings"]["120586"]["lots"]
    jan_lots = [lot for lot in icici_lots if lot["date"].startswith("2027-01")]
    assert len(jan_lots) == 1
    assert jan_lots[0]["date"] == "2027-01-06"
    assert jan_lots[0]["provenance"] == "auto_sip_est"
    assert math.isclose(jan_lots[0]["net_inr"], round(1000.0 * (1.0 - 0.00005), 2), rel_tol=1e-6)
    # Frozen fund 145206 must receive zero new installments
    tata_jan = [lot for lot in synced["holdings"]["145206"]["lots"] if lot["date"].startswith("2027-01")]
    assert tata_jan == []

    # Second run on same date is strictly idempotent
    synced2, events2 = sync_autonomous_sips(synced, amfi, as_of_date=date(2027, 1, 7))
    assert events2 == []
    assert len(synced2["holdings"]["120586"]["lots"]) == len(icici_lots)


def test_solve_xirr_guarded_edge_cases() -> None:
    """Invalid/single/one-sided cashflows return None cleanly; valid series solves accurately."""
    assert solve_xirr_guarded([]) is None
    assert solve_xirr_guarded([(pd.Timestamp("2026-01-01"), -1000.0)]) is None
    assert solve_xirr_guarded([(pd.Timestamp("2026-01-01"), -1000.0), (pd.Timestamp("2026-02-01"), -1000.0)]) is None

    # Exact +10% 1-year growth
    res = solve_xirr_guarded([(pd.Timestamp("2025-01-01"), -1000.0), (pd.Timestamp("2026-01-01"), 1100.0)])
    assert res is not None and 9.9 <= res <= 10.1


def test_atomic_json_rejects_nan_and_validates_schema(tmp_path: Path) -> None:
    """NaN/Inf values must sanitize cleanly and validate strictly against daily_pulse.schema.json."""
    dirty = {"a": float("nan"), "b": [1.0, float("inf")]}
    clean = sanitize_json(dirty)
    assert clean == {"a": None, "b": [1.0, None]}

    ledger = load_seed_ledger()
    dates = pd.date_range("2025-01-01", "2026-12-08", freq="B")
    amfi = {
        c: pd.Series(100.0 + (pd.RangeIndex(len(dates)) * 0.05), index=dates)
        for c in ("120586", "118989", "147946", "148516", "145206", "120716", "147666", "147622", "147623")
    }
    cfg = json.loads((CONFIG_DIR / "portfolio_config.json").read_text())
    pulse = build_daily_pulse(ledger, amfi, {}, cfg)
    out_file = tmp_path / "daily_pulse.json"
    written = atomic_write_json(pulse, out_file, "daily_pulse.schema.json")
    assert out_file.exists()
    assert written["common_amfi_date"] == dates[-1].strftime("%Y-%m-%d")


def test_qual_meta_stale_detection() -> None:
    """Health snapshot flags stale qual_meta when age > 100 days."""
    cfg = json.loads((CONFIG_DIR / "portfolio_config.json").read_text())
    qual = json.loads((CONFIG_DIR / "qual_meta.json").read_text())
    h_fresh = build_health_snapshot(
        {"status": "healthy"}, {"status": "healthy"}, {"status": "healthy"}, {"status": "skipped"},
        qual, cfg, {}, today_ist=date(2026, 12, 20),
    )
    assert h_fresh["qual_meta_freshness"]["is_stale"] is False

    h_stale = build_health_snapshot(
        {"status": "healthy"}, {"status": "healthy"}, {"status": "healthy"}, {"status": "skipped"},
        qual, cfg, {}, today_ist=date(2027, 4, 15),
    )
    assert h_stale["qual_meta_freshness"]["is_stale"] is True
    assert h_stale["qual_meta_freshness"]["age_days"] > 100


def test_zero_pii_and_zero_secrets_in_repo() -> None:
    """Ensure no accidental PII keys, emails, folio IDs, or API keys exist in config/ or src/."""
    forbidden = ("order_id", "@gmail.com", "FIREBASE_TOKEN", "AIzaSy", "nvapi-", "gsk_", "folio_no", "pan_number")
    for folder in (CONFIG_DIR, REPO_ROOT / "src"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in (".json", ".py"):
                txt = path.read_text(encoding="utf-8", errors="ignore")
                for needle in forbidden:
                    assert needle not in txt, f"Forbidden PII/secret token {needle!r} found in {path}"


def test_ledger_seed_schema_and_unique_tx_ids() -> None:
    """config/ledger_seed.json must validate against ledger_seed.schema.json with unique tx_ids and zero PII."""
    from calm_signal.validators.json_io import validate_against_schema

    seed = json.loads((CONFIG_DIR / "ledger_seed.json").read_text(encoding="utf-8"))
    validate_against_schema(seed, "ledger_seed.schema.json")
    for code, holding in seed["holdings"].items():
        tx_ids = [lot["tx_id"] for lot in holding["lots"]]
        assert len(tx_ids) == len(set(tx_ids)), f"Duplicate tx_id in {code}"
        assert holding["installments"] == len(holding["lots"])


def test_committed_v1_snapshots_validate_against_schemas() -> None:
    """All committed data/v1/*.json artifacts must pass strict Draft 2020-12 schema validation."""
    from calm_signal.settings import DATA_V1_DIR
    from calm_signal.validators.json_io import validate_against_schema

    mapping = {
        "daily_pulse.json": "daily_pulse.schema.json",
        "weekly_deepdive.json": "weekly_deepdive.schema.json",
        "news.json": "news.schema.json",
        "explanations.json": "explanations.schema.json",
        "health.json": "health.schema.json",
        "history_series.json": "history_series.schema.json",
    }
    for fname, schema_name in mapping.items():
        fp = DATA_V1_DIR / fname
        if fp.exists():
            validate_against_schema(json.loads(fp.read_text(encoding="utf-8")), schema_name)
