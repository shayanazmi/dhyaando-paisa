"""Weekly Deep-Dive payload builder: structural checks, 11 statistical metrics, peer rankings."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from calm_signal.analytics.quant_core import (
    get_horizon_cagr,
    monthly_returns_dec,
    monthly_rolling_sip_xirr,
    safe_round,
    summarize_rolling,
)
from calm_signal.analytics.statistical_suite import (
    compute_block_bootstrap_cone,
    compute_cusum_drift,
    compute_jensen_alpha_hac,
    compute_portfolio_diversification_and_crisis,
    compute_psr_and_ir,
    compute_rbsa_style_drift,
    compute_tail_and_drawdown_metrics,
    compute_timing_tests,
)
from calm_signal.settings import utc_now_iso


def _project_sip_corpus(current_corpus: float, monthly_sip: float, ann_rate_pct: float | None, months: int) -> float | None:
    if ann_rate_pct is None or not math.isfinite(ann_rate_pct):
        return None
    r_m = (1.0 + ann_rate_pct / 100.0) ** (1.0 / 12.0) - 1.0
    if abs(r_m) < 1e-9:
        return round(current_corpus + monthly_sip * months, 0)
    fv_curr = current_corpus * ((1.0 + r_m) ** months)
    fv_sip = monthly_sip * (((1.0 + r_m) ** months - 1.0) / r_m)
    return round(fv_curr + fv_sip, 0)


def build_weekly_deepdive(
    daily_pulse: dict[str, Any],
    ledger: dict[str, Any],
    amfi_series: dict[str, pd.Series],
    qual_meta: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Assemble weekly_deepdive.json (strictly existing/general comparisons, zero new fund recommendations)."""
    common_dt = daily_pulse["common_amfi_date"]
    goal_cfg = config.get("goal", {})
    rf_ann = float(goal_cfg.get("risk_free_rate_ann", 0.067))
    target_corpus = float(goal_cfg.get("target_corpus_inr", 136000))
    horizon_months = int(goal_cfg.get("horizon_months", 36))
    monthly_sip = float(daily_pulse["portfolio"]["monthly_sip_total_inr"])
    curr_corpus = float(daily_pulse["portfolio"]["current"])

    funds = daily_pulse["funds"]
    short_names = {c: f["short_name"] for c, f in funds.items()}
    weights = {c: f["weight_pct"] / 100.0 for c, f in funds.items()}

    # Monthly return series cut at common_dt
    fund_m: dict[str, pd.Series] = {}
    for k, f_row in funds.items():
        sc = str(f_row.get("scheme_code") or k.split("::")[0])
        s = amfi_series[sc].loc[:common_dt]
        fund_m[k] = monthly_returns_dec(s)

    nifty50_s = amfi_series.get("120716")
    nifty50_m = monthly_returns_dec(nifty50_s.loc[:common_dt]) if nifty50_s is not None and not nifty50_s.empty else None

    # Portfolio weighted monthly return series over common overlapping months
    port_df = pd.DataFrame({c: s for c, s in fund_m.items() if not s.empty}).dropna()
    if not port_df.empty:
        w_vec = [weights[c] for c in port_df.columns]
        w_sum = sum(w_vec) or 1.0
        w_norm = [w / w_sum for w in w_vec]
        port_m = pd.Series(port_df.values @ w_norm, index=port_df.index, name="portfolio")
        port_nav_synthetic = (1.0 + port_m).cumprod() * 100.0
        port_nav_synthetic.index = port_m.index.to_timestamp(how="end")
    else:
        port_m = pd.Series(dtype=float)
        port_nav_synthetic = pd.Series(dtype=float)

    # 1. TWR vs XIRR divergence
    port_twr_ann = None
    twr_vs_xirr_diff = None
    if len(port_m) >= 6:
        total_comp = float((1.0 + port_m).prod())
        years = len(port_m) / 12.0
        if total_comp > 0 and years > 0:
            port_twr_ann = safe_round(((total_comp ** (1.0 / years)) - 1.0) * 100.0, 2)
            xirr_v = daily_pulse["portfolio"].get("xirr_pct")
            xirr_scope = daily_pulse["portfolio"].get("xirr_scope", "full_verified")
            if xirr_v is not None and xirr_scope == "full_verified":
                twr_vs_xirr_diff = safe_round(float(xirr_v) - port_twr_ann, 2)

    # 2. Portfolio-level econometric metrics
    port_alpha = compute_jensen_alpha_hac(port_m, nifty50_m, rf_ann) if nifty50_m is not None else {"reason": "missing benchmark"}
    port_psr_ir = compute_psr_and_ir(port_m, nifty50_m, rf_ann)
    port_timing = compute_timing_tests(port_m, nifty50_m, rf_ann) if nifty50_m is not None else {"reason": "missing benchmark"}
    port_tail = compute_tail_and_drawdown_metrics(port_nav_synthetic, port_m, rf_ann)
    port_cusum = compute_cusum_drift(port_m, nifty50_m) if nifty50_m is not None else {"reason": "missing benchmark"}
    port_div = compute_portfolio_diversification_and_crisis(fund_m, weights, nifty50_m, short_names)
    port_rbsa = compute_rbsa_style_drift(port_m, amfi_series)

    # Deterministic Goal Cone + Moving Block Bootstrap Cone
    roll3_proxy = pd.Series(dtype=float)
    if nifty50_s is not None and not nifty50_s.empty:
        roll3_proxy = monthly_rolling_sip_xirr(nifty50_s.loc[:common_dt], 36)
    roll3_summary = summarize_rolling(roll3_proxy)
    r_p25 = roll3_summary.get("p25_pct") or 8.5
    r_med = roll3_summary.get("median_pct") or 12.0
    r_p75 = roll3_summary.get("p75_pct") or 16.5

    goal_cone = {
        "target_corpus_inr": target_corpus,
        "horizon_months": horizon_months,
        "current_corpus_inr": curr_corpus,
        "monthly_sip_inr": monthly_sip,
        "deterministic": {
            "p25_rate_pct": r_p25,
            "median_rate_pct": r_med,
            "p75_rate_pct": r_p75,
            "p25_corpus_inr": _project_sip_corpus(curr_corpus, monthly_sip, r_p25, horizon_months),
            "median_corpus_inr": _project_sip_corpus(curr_corpus, monthly_sip, r_med, horizon_months),
            "p75_corpus_inr": _project_sip_corpus(curr_corpus, monthly_sip, r_p75, horizon_months),
        },
        "bootstrap": compute_block_bootstrap_cone(
            port_m=port_m,
            current_corpus=curr_corpus,
            monthly_sip=monthly_sip,
            horizon_months=horizon_months,
            block_length=6,
            n_boot=2000,
            seed=42,
        ),
    }

    # Add probability of reaching target inside bootstrap if computable
    boot_med = goal_cone["bootstrap"].get("median_inr")
    if boot_med is not None:
        # Estimate roughly from quantiles or keep informative note
        goal_cone["median_beats_target"] = boot_med >= target_corpus

    # Per-fund comprehensive quant breakdown
    funds_quant: dict[str, Any] = {}
    for code, f_row in funds.items():
        nav_s = amfi_series[code].loc[:common_dt]
        tri_code = f_row.get("tri_proxy")
        tri_s = amfi_series.get(str(tri_code)).loc[:common_dt] if tri_code and str(tri_code) in amfi_series else None
        tri_m = monthly_returns_dec(tri_s) if tri_s is not None else None

        roll_2y = summarize_rolling(
            monthly_rolling_sip_xirr(nav_s, 24),
            monthly_rolling_sip_xirr(tri_s, 24) if tri_s is not None else None,
        )
        roll_3y = summarize_rolling(
            monthly_rolling_sip_xirr(nav_s, 36),
            monthly_rolling_sip_xirr(tri_s, 36) if tri_s is not None else None,
        )

        funds_quant[code] = {
            "scheme_code": code,
            "short_name": f_row["short_name"],
            "cagr_3y_pct": get_horizon_cagr(nav_s, 3),
            "cagr_5y_pct": get_horizon_cagr(nav_s, 5),
            "jensen_alpha_hac": compute_jensen_alpha_hac(fund_m[code], tri_m, rf_ann) if tri_m is not None else None,
            "psr_ir": compute_psr_and_ir(fund_m[code], tri_m, rf_ann),
            "timing": compute_timing_tests(fund_m[code], tri_m, rf_ann) if tri_m is not None else None,
            "tail_drawdown": compute_tail_and_drawdown_metrics(nav_s, fund_m[code], rf_ann),
            "cusum": compute_cusum_drift(fund_m[code], tri_m) if tri_m is not None else None,
            "rolling_2y_sip": roll_2y,
            "rolling_3y_sip": roll_3y,
        }

    # Structural rules: Allocation Drift, SmallCap+ESG<=30%, Tata SC recovery, Qual flags
    drift_rows: list[dict[str, Any]] = []
    for code, f_row in funds.items():
        if not f_row["active"]:
            continue
        tgt = float(f_row["target_corpus_pct"])
        wt = float(f_row["weight_pct"])
        drift_rows.append({
            "scheme_code": code,
            "short_name": f_row["short_name"],
            "actual_weight_pct": wt,
            "target_weight_pct": tgt,
            "drift_pct": safe_round(wt - tgt, 2),
        })

    sc_esg_weight = sum(
        f["weight_pct"] for f in funds.values() if f["category"] in ("Small Cap", "Thematic ESG")
    )
    sc_esg_cap = float(goal_cfg.get("smallcap_esg_cap_pct", 30.0))

    frozen_holdings: list[dict[str, Any]] = []
    for code, f_row in funds.items():
        if not f_row.get("active", True) or f_row.get("status") == "frozen":
            gap_cost = round(float(f_row["invested"]) - float(f_row["current"]), 2)
            frozen_holdings.append({
                "scheme_code": code,
                "short_name": f_row["short_name"],
                "status": "frozen",
                "invested": f_row["invested"],
                "current": f_row["current"],
                "pnl_pct": f_row["pnl_pct"],
                "drawdown_from_peak_pct": f_row["drawdown_full_curr_pct"],
                "recovery_gap_to_cost_inr": max(0.0, gap_cost),
            })

    tata_recovery = next((fh for fh in frozen_holdings if fh["scheme_code"] == "145206"), None)

    # 6-Factor qualitative / bias & inversion flags (strictly scoped to user's actual held funds)
    held_qual = qual_meta.get("held_funds", {})
    overlap_notes = qual_meta.get("portfolio_overlap_notes", {})
    qual_flags: list[dict[str, Any]] = []
    sector_exposure_pct: float | None = None
    if held_qual and set(funds.keys()) == set(held_qual.keys()) and overlap_notes:
        fin_pct = float(overlap_notes.get("financials_sector_exposure_pct", 0.0))
        fin_thresh = float(overlap_notes.get("sector_concentration_threshold_pct", 25.0))
        sector_exposure_pct = fin_pct
        if fin_pct > fin_thresh:
            qual_flags.append({
                "scope": "Portfolio",
                "factor": "Sector Concentration",
                "severity": "watch",
                "detail": f"Financials exposure at {fin_pct:.2f}% exceeds {fin_thresh:.0f}% threshold.",
            })

    for code, q in held_qual.items():
        if code not in funds:
            continue
        aum = float(q.get("aum_cr", 0))
        aum_thr = float(q.get("aum_bloat_threshold_cr", 999999))
        if aum > aum_thr:
            qual_flags.append({
                "scope": q.get("short_name", code),
                "factor": "AUM Bloat",
                "severity": "watch",
                "detail": f"AUM Rs.{aum:,.0f} Cr exceeds category liquidity threshold (Rs.{aum_thr:,.0f} Cr).",
            })
        tenure = float(q.get("tenure_yrs", 0))
        if tenure < 5.0:
            qual_flags.append({
                "scope": q.get("short_name", code),
                "factor": "Manager Tenure",
                "severity": "watch",
                "detail": f"Current lead manager tenure {tenure:.1f}y is under 5Y seasoning threshold.",
            })
        ter = float(q.get("ter_pct", 0))
        med_ter = float(q.get("cat_median_ter_pct", 999))
        if ter > med_ter:
            qual_flags.append({
                "scope": q.get("short_name", code),
                "factor": "TER Drag",
                "severity": "calm",
                "detail": f"Direct TER {ter:.2f}% sits slightly above category median {med_ter:.2f}%.",
            })

    # Category Peer Benchmarking (descriptive ranking scoped to categories held by this portfolio)
    held_cats = {str(f.get("category", "")).lower() for f in funds.values()}
    peer_buckets: list[str] = []
    if any("small" in cat for cat in held_cats):
        peer_buckets.append("small_cap")
    if any("esg" in cat or "ethical" in cat for cat in held_cats):
        peer_buckets.append("esg_ethical")

    peer_rankings: dict[str, list[dict[str, Any]]] = {}
    for bucket in peer_buckets:
        rows: list[dict[str, Any]] = []
        for _, p_meta in qual_meta.get(bucket, {}).items():
            c_code = str(p_meta.get("code", ""))
            s_nav = amfi_series.get(c_code)
            cagr_3y = get_horizon_cagr(s_nav.loc[:common_dt], 3) if s_nav is not None and not s_nav.empty else None
            cagr_5y = get_horizon_cagr(s_nav.loc[:common_dt], 5) if s_nav is not None and not s_nav.empty else None
            rows.append({
                "code": c_code,
                "name": p_meta.get("name", c_code),
                "is_held": c_code in funds,
                "aum_cr": p_meta.get("aum_cr"),
                "ter_pct": p_meta.get("ter_pct"),
                "tenure_yrs": p_meta.get("tenure_yrs"),
                "cagr_3y_pct": cagr_3y,
                "cagr_5y_pct": cagr_5y,
                "ethical_screen": p_meta.get("ethical_screen"),
            })
        rows.sort(key=lambda r: (r["cagr_3y_pct"] is not None, r["cagr_3y_pct"] or -999.0), reverse=True)
        peer_rankings[bucket] = rows

    return {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "common_amfi_date": common_dt,
        "structural": {
            "allocation_drift": drift_rows,
            "smallcap_esg_weight_pct": safe_round(sc_esg_weight, 2),
            "smallcap_esg_cap_pct": sc_esg_cap,
            "smallcap_esg_within_cap": sc_esg_weight <= sc_esg_cap,
            "sector_exposure_pct": sector_exposure_pct,
            "frozen_holdings": frozen_holdings,
            "tata_small_cap_recovery": tata_recovery,
            "qualitative_flags": qual_flags,
        },
        "statistical_suite": {
            "twr_ann_pct": port_twr_ann,
            "xirr_pct": daily_pulse["portfolio"].get("xirr_pct"),
            "twr_xirr_divergence_pct": twr_vs_xirr_diff,
            "goal_cone": goal_cone,
            "jensen_alpha_hac": port_alpha,
            "psr_ir": port_psr_ir,
            "timing": port_timing,
            "tail_drawdown": port_tail,
            "cusum": port_cusum,
            "diversification_and_crisis": port_div,
            "rbsa_style_drift": port_rbsa,
        },
        "funds_quant": funds_quant,
        "peer_rankings": peer_rankings,
        "methodology_notes": {
            "rolling_overlap_disclosure": "Rolling 2Y and 3Y SIP XIRR windows step monthly and therefore overlap across adjacent periods.",
            "horizon_warning": "2-3 years is a short horizon for equity mutual funds; interim drawdowns reflect normal cycle variance.",
            "educational_disclaimer": "Educational & Engineering Project — Not SEBI-Registered Investment Advice. Covers existing portfolio holdings and broad benchmarks only.",
        },
    }
