"""Increment 2 tests: 11 statistical suite metrics, golden math, and edge guards."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from calm_signal.analytics.daily import build_daily_pulse
from calm_signal.analytics.statistical_suite import (
    compute_block_bootstrap_cone,
    compute_cusum_drift,
    compute_jensen_alpha_hac,
    compute_portfolio_diversification_and_crisis,
    compute_psr_and_ir,
    compute_tail_and_drawdown_metrics,
)
from calm_signal.analytics.weekly import build_weekly_deepdive
from calm_signal.ledger.sip_ledger import load_seed_ledger
from calm_signal.settings import CONFIG_DIR
from calm_signal.validators.json_io import atomic_write_json


def test_jensen_alpha_hac_and_edge_guards() -> None:
    """Jensen Alpha recovers true beta/alpha on correlated series and returns None on tiny/flat samples."""
    idx = pd.period_range("2022-01", "2025-12", freq="M")
    rng = np.random.default_rng(7)
    rb = pd.Series(0.01 + rng.normal(0.0, 0.04, size=len(idx)), index=idx)
    rf_ann = 0.06
    rf_m = (1.0 + rf_ann) ** (1.0 / 12.0) - 1.0
    rp = rf_m + 0.004 + 1.15 * (rb - rf_m) + rng.normal(0.0, 0.005, size=len(idx))

    res = compute_jensen_alpha_hac(rp, rb, rf_ann)
    assert res["months"] == len(idx)
    assert 1.05 <= res["beta"] <= 1.25
    assert res["alpha_ann_pct"] is not None and res["alpha_ann_pct"] > 3.0
    assert res["significant_5pct"] is True

    # Short sample (<6 months) -> clean None
    short_res = compute_jensen_alpha_hac(rp.iloc[:4], rb.iloc[:4], rf_ann)
    assert short_res["alpha_ann_pct"] is None
    assert "insufficient" in short_res["reason"]

    # Zero benchmark variance -> clean None
    flat_b = pd.Series(0.01, index=idx)
    flat_res = compute_jensen_alpha_hac(rp, flat_b, rf_ann)
    assert flat_res["alpha_ann_pct"] is None
    assert "zero" in flat_res["reason"]


def test_tail_drawdown_zero_dd_guard() -> None:
    """Monotonically rising NAV produces zero Ulcer Index and safe None Calmar with reason."""
    dates = pd.date_range("2024-01-01", periods=40, freq="ME")
    nav = pd.Series(np.linspace(100.0, 140.0, len(dates)), index=dates)
    rp_m = nav.pct_change().dropna()
    rp_m.index = rp_m.index.to_period("M")

    res = compute_tail_and_drawdown_metrics(nav, rp_m, 0.06)
    assert res["ulcer_index"] == 0.0
    assert res["calmar_3y"] is None
    assert res["calmar_note"] == "zero drawdown"


def test_cusum_regime_alert_and_psr() -> None:
    """CUSUM detects persistent outperformance drift and PSR ranks positive Sharpe cleanly."""
    idx = pd.period_range("2023-01", "2025-12", freq="M")
    rng = np.random.default_rng(11)
    rb = pd.Series(0.008 + rng.normal(0.0, 0.03, len(idx)), index=idx)
    rp_outperform = rb + 0.015 + rng.normal(0.0, 0.004, len(idx))

    cusum = compute_cusum_drift(rp_outperform, rb, k_sigma=0.5, h_sigma=4.0)
    assert cusum["alert"] is True
    assert cusum["direction"] == "outperformance"

    psr = compute_psr_and_ir(rp_outperform, rb, 0.06)
    assert psr["psr_pct"] is not None and psr["psr_pct"] > 90.0
    assert psr["information_ratio"] is not None and psr["information_ratio"] > 1.0


def test_diversification_ccr_sums_to_100_and_bootstrap_seed() -> None:
    """CCR % contributions sum to 100%, and fixed-seed block bootstrap is bit-reproducible."""
    idx = pd.period_range("2023-01", "2025-12", freq="M")
    rng = np.random.default_rng(99)
    m = {
        "A": pd.Series(0.01 + rng.normal(0.0, 0.04, len(idx)), index=idx),
        "B": pd.Series(0.009 + rng.normal(0.0, 0.05, len(idx)), index=idx),
    }
    n50 = pd.Series(0.008 + rng.normal(0.0, 0.04, len(idx)), index=idx)
    div = compute_portfolio_diversification_and_crisis(m, {"A": 0.6, "B": 0.4}, n50, {"A": "Fund A", "B": "Fund B"})
    total_ccr = sum(row["ccr_pct"] for row in div["risk_contributions"])
    assert abs(total_ccr - 100.0) <= 0.1
    assert len(div["crisis_correlation"]["matrix"]) == 2

    b1 = compute_block_bootstrap_cone(m["A"], 30000.0, 2000.0, horizon_months=36, block_length=6, n_boot=500, seed=42)
    b2 = compute_block_bootstrap_cone(m["A"], 30000.0, 2000.0, horizon_months=36, block_length=6, n_boot=500, seed=42)
    assert b1["median_inr"] == b2["median_inr"]
    assert b1["p10_inr"] <= b1["p25_inr"] <= b1["median_inr"] <= b1["p75_inr"] <= b1["p90_inr"]


def test_weekly_deepdive_schema_validation(tmp_path: Path) -> None:
    """End-to-end weekly_deepdive payload validates strictly against weekly_deepdive.schema.json."""
    ledger = load_seed_ledger()
    dates = pd.date_range("2021-01-01", "2026-12-08", freq="B")
    rng = np.random.default_rng(123)
    codes = ("120586", "118989", "147946", "148516", "145206", "120716", "147666", "147622", "147623")
    amfi = {}
    for code in codes:
        rets = rng.normal(0.0005, 0.009, size=len(dates))
        amfi[code] = pd.Series(100.0 * np.cumprod(1.0 + rets), index=dates)

    cfg = json.loads((CONFIG_DIR / "portfolio_config.json").read_text())
    qual = json.loads((CONFIG_DIR / "qual_meta.json").read_text())
    pulse = build_daily_pulse(ledger, amfi, {}, cfg)
    weekly = build_weekly_deepdive(pulse, ledger, amfi, qual, cfg)
    out = atomic_write_json(weekly, tmp_path / "weekly_deepdive.json", "weekly_deepdive.schema.json")
    assert out["schema_version"] == "1.0"
    assert len(out["structural"]["allocation_drift"]) == 4
