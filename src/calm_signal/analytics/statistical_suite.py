"""Advanced weekly quant & econometric suite (11 metrics, deterministic edge guards)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy.optimize import minimize
from scipy.stats import kurtosis, norm, skew

from calm_signal.analytics.quant_core import (
    compute_drawdown_stats,
    get_horizon_cagr,
    monthly_returns_dec,
    safe_round,
)


def compute_jensen_alpha_hac(
    rp_m: pd.Series,
    rb_m: pd.Series,
    rf_ann: float,
    maxlags: int = 3,
) -> dict[str, Any]:
    """OLS Jensen's Alpha with Newey-West HAC standard errors on overlapping monthly returns."""
    joined = pd.concat([rp_m.rename("p"), rb_m.rename("b")], axis=1, join="inner").dropna()
    n = len(joined)
    if n < 6:
        return {"months": n, "alpha_ann_pct": None, "beta": None, "t_stat_hac": None, "p_value_hac": None, "r_squared": None, "reason": "insufficient overlapping months (<6)"}
    if float(joined["b"].var(ddof=1)) <= 1e-12:
        return {"months": n, "alpha_ann_pct": None, "beta": None, "t_stat_hac": None, "p_value_hac": None, "r_squared": None, "reason": "zero benchmark variance"}

    rf_m = (1.0 + rf_ann) ** (1.0 / 12.0) - 1.0
    ex_p = joined["p"].values - rf_m
    ex_b = sm.add_constant(joined["b"].values - rf_m, has_constant="add")
    lags = min(maxlags, max(1, n // 4))
    model = sm.OLS(ex_p, ex_b).fit(cov_type="HAC", cov_kwds={"maxlags": lags})

    alpha_m = float(model.params[0])
    beta = float(model.params[1])
    t_alpha = float(model.tvalues[0])
    p_alpha = float(model.pvalues[0])
    alpha_ann = ((1.0 + alpha_m) ** 12.0 - 1.0) * 100.0 if (1.0 + alpha_m) > 0 else alpha_m * 1200.0

    return {
        "months": int(n),
        "alpha_ann_pct": safe_round(alpha_ann, 2),
        "beta": safe_round(beta, 3),
        "t_stat_hac": safe_round(t_alpha, 3),
        "p_value_hac": safe_round(p_alpha, 4),
        "r_squared": safe_round(float(model.rsquared), 4),
        "significant_5pct": bool(math.isfinite(p_alpha) and p_alpha < 0.05),
        "reason": None,
    }


def compute_psr_and_ir(
    rp_m: pd.Series,
    rb_m: pd.Series | None,
    rf_ann: float,
    sr_benchmark_ann: float = 0.0,
) -> dict[str, Any]:
    """Compute Bailey & Lopez de Prado Probabilistic Sharpe Ratio (PSR) and Information Ratio."""
    clean_p = rp_m.dropna()
    n = len(clean_p)
    if n < 6:
        return {"months": n, "sharpe_ann": None, "psr_pct": None, "information_ratio": None, "tracking_error_pct": None, "reason": "insufficient months (<6)"}

    rf_m = (1.0 + rf_ann) ** (1.0 / 12.0) - 1.0
    ex_p = clean_p.values - rf_m
    sd_m = float(np.std(ex_p, ddof=1))
    if sd_m <= 1e-12:
        return {"months": n, "sharpe_ann": None, "psr_pct": None, "information_ratio": None, "tracking_error_pct": None, "reason": "zero excess return variance"}

    sr_m = float(np.mean(ex_p)) / sd_m
    sr_ann = sr_m * math.sqrt(12.0)
    sr_star_m = sr_benchmark_ann / math.sqrt(12.0)

    g3 = float(skew(ex_p, bias=False)) if n >= 3 else 0.0
    g4 = float(kurtosis(ex_p, fisher=False, bias=False)) if n >= 4 else 3.0  # raw kurtosis
    denom_sq = 1.0 - g3 * sr_m + ((g4 - 1.0) / 4.0) * (sr_m**2)
    if denom_sq <= 1e-12 or not math.isfinite(denom_sq):
        psr_pct = None
    else:
        z_psr = ((sr_m - sr_star_m) * math.sqrt(max(1, n - 1))) / math.sqrt(denom_sq)
        psr_pct = safe_round(float(norm.cdf(z_psr) * 100.0), 2)

    ir = None
    te_ann_pct = None
    if rb_m is not None and not rb_m.dropna().empty:
        joined = pd.concat([clean_p.rename("p"), rb_m.dropna().rename("b")], axis=1, join="inner").dropna()
        if len(joined) >= 6:
            active = joined["p"].values - joined["b"].values
            te_m = float(np.std(active, ddof=1))
            if te_m > 1e-12:
                te_ann_pct = safe_round(te_m * math.sqrt(12.0) * 100.0, 2)
                ir = safe_round((float(np.mean(active)) * 12.0) / (te_m * math.sqrt(12.0)), 3)

    return {
        "months": int(n),
        "sharpe_ann": safe_round(sr_ann, 3),
        "psr_pct": psr_pct,
        "information_ratio": ir,
        "tracking_error_pct": te_ann_pct,
        "reason": None,
    }


def compute_timing_tests(rp_m: pd.Series, rb_m: pd.Series, rf_ann: float) -> dict[str, Any]:
    """Treynor-Mazuy (quadratic) and Henriksson-Merton (up-capture kink) timing gamma."""
    joined = pd.concat([rp_m.rename("p"), rb_m.rename("b")], axis=1, join="inner").dropna()
    n = len(joined)
    if n < 12:
        return {"months": n, "tm_gamma": None, "tm_p_value": None, "hm_gamma": None, "hm_p_value": None, "reason": "insufficient overlapping months (<12)"}
    if float(joined["b"].var(ddof=1)) <= 1e-12:
        return {"months": n, "tm_gamma": None, "tm_p_value": None, "hm_gamma": None, "hm_p_value": None, "reason": "zero benchmark variance"}

    rf_m = (1.0 + rf_ann) ** (1.0 / 12.0) - 1.0
    y = joined["p"].values - rf_m
    xb = joined["b"].values - rf_m
    lags = min(3, max(1, n // 5))

    x_tm = np.column_stack([np.ones(n), xb, xb**2])
    m_tm = sm.OLS(y, x_tm).fit(cov_type="HAC", cov_kwds={"maxlags": lags})

    x_hm = np.column_stack([np.ones(n), xb, np.maximum(0.0, xb)])
    m_hm = sm.OLS(y, x_hm).fit(cov_type="HAC", cov_kwds={"maxlags": lags})

    return {
        "months": int(n),
        "tm_gamma": safe_round(float(m_tm.params[2]), 3),
        "tm_p_value": safe_round(float(m_tm.pvalues[2]), 4),
        "hm_gamma": safe_round(float(m_hm.params[2]), 3),
        "hm_p_value": safe_round(float(m_hm.pvalues[2]), 4),
        "reason": None,
    }


def compute_tail_and_drawdown_metrics(
    nav_series: pd.Series,
    rp_m: pd.Series,
    rf_ann: float,
    window_months: int = 36,
) -> dict[str, Any]:
    """Ulcer Index, Calmar Ratio, 95% Expected Shortfall (CVaR), and Omega Ratio."""
    if nav_series is None or len(nav_series) < 2:
        return {
            "ulcer_index": None,
            "calmar_3y": None,
            "cvar_95_monthly_pct": None,
            "omega_ratio": None,
            "max_dd_pct": None,
            "recovery_days": None,
            "reason": "insufficient series length (<2)",
        }

    dd_df = (nav_series / nav_series.cummax() - 1.0) * 100.0
    ulcer = float(np.sqrt(np.mean(dd_df.values**2)))
    dd_stats = compute_drawdown_stats(nav_series)
    max_dd = dd_stats.get("depth_pct")
    cagr_3y = get_horizon_cagr(nav_series, 3)

    calmar = None
    calmar_reason = None
    if max_dd is None or max_dd == 0.0:
        calmar_reason = "zero drawdown"
    elif cagr_3y is None:
        calmar_reason = "history under 3Y"
    else:
        calmar = safe_round(cagr_3y / abs(float(max_dd)), 3)

    # Aligned tail window (36-60 months where available)
    tail_r = rp_m.dropna().iloc[-min(len(rp_m.dropna()), max(window_months, 60)):]
    cvar_95 = None
    omega = None
    if len(tail_r) >= 12:
        arr = tail_r.values.astype(float)
        q05 = np.quantile(arr, 0.05)
        tail_vals = arr[arr <= q05]
        if len(tail_vals) > 0:
            cvar_95 = safe_round(float(np.mean(tail_vals) * 100.0), 2)
        rf_m = (1.0 + rf_ann) ** (1.0 / 12.0) - 1.0
        gains = float(np.sum(np.maximum(arr - rf_m, 0.0)))
        losses = float(np.sum(np.maximum(rf_m - arr, 0.0)))
        omega = safe_round(gains / losses, 3) if losses > 1e-12 else None

    return {
        "ulcer_index": safe_round(ulcer, 2),
        "calmar_3y": calmar,
        "calmar_note": calmar_reason,
        "cvar_95_monthly_pct": cvar_95,
        "omega_ratio": omega,
        "max_dd_pct": max_dd,
        "recovery_days": dd_stats.get("recovery_days"),
        "reason": None,
    }


def compute_portfolio_diversification_and_crisis(
    fund_returns_m: dict[str, pd.Series],
    weights: dict[str, float],
    nifty50_m: pd.Series | None,
    short_names: dict[str, str],
) -> dict[str, Any]:
    """Diversification Ratio, MCR/CCR %, and 5x5 Crisis Correlation Matrix (down Nifty months)."""
    df = pd.DataFrame({c: s for c, s in fund_returns_m.items() if not s.empty}).dropna()
    codes = list(df.columns)
    if len(df) < 12 or len(codes) < 2:
        return {
            "months": int(len(df)),
            "diversification_ratio": None,
            "risk_contributions": [],
            "crisis_correlation": {"codes": codes, "labels": [short_names.get(c, c) for c in codes], "matrix": [], "down_months": 0},
            "reason": "insufficient common history (<12m)",
        }

    w = np.array([max(0.0, float(weights.get(c, 0.0))) for c in codes], dtype=float)
    w_sum = float(np.sum(w))
    if w_sum <= 0:
        w = np.ones(len(codes), dtype=float) / len(codes)
    else:
        w = w / w_sum

    # 36-month aligned window where possible
    win = df.iloc[-min(len(df), 36):]
    cov = win.cov().values * 12.0
    vols = np.sqrt(np.maximum(np.diag(cov), 0.0))
    port_var = float(w.T @ cov @ w)
    port_vol = math.sqrt(port_var) if port_var > 0 else 0.0

    div_ratio = safe_round(float(np.dot(w, vols) / port_vol), 3) if port_vol > 1e-12 else None
    risk_contrib: list[dict[str, Any]] = []
    if port_vol > 1e-12:
        mcr = (cov @ w) / port_vol
        ccr_pct = (w * mcr / port_vol) * 100.0
        for i, c in enumerate(codes):
            risk_contrib.append({
                "scheme_code": c,
                "short_name": short_names.get(c, c),
                "weight_pct": safe_round(float(w[i] * 100.0), 2),
                "ann_vol_pct": safe_round(float(vols[i] * 100.0), 2),
                "mcr_ann_pct": safe_round(float(mcr[i] * 100.0), 2),
                "ccr_pct": safe_round(float(ccr_pct[i]), 2),
            })

    # Crisis correlation on down Nifty50 months (full pairwise available down months)
    full_df = pd.DataFrame({c: s for c, s in fund_returns_m.items() if not s.empty})
    down_count = 0
    if nifty50_m is not None and not nifty50_m.empty:
        down_idx = nifty50_m[nifty50_m < 0.0].index
        sub_crisis = full_df.loc[full_df.index.intersection(down_idx)]
        down_count = int(len(sub_crisis))
        corr_df = sub_crisis[codes].corr(min_periods=4)
    else:
        corr_df = full_df[codes].corr(min_periods=6)

    matrix = [
        [safe_round(corr_df.loc[r, c], 3) if pd.notna(corr_df.loc[r, c]) else None for c in codes]
        for r in codes
    ]

    return {
        "months_cov": int(len(win)),
        "diversification_ratio": div_ratio,
        "portfolio_ann_vol_pct": safe_round(port_vol * 100.0, 2) if port_vol > 0 else None,
        "risk_contributions": risk_contrib,
        "crisis_correlation": {
            "codes": codes,
            "labels": [short_names.get(c, c) for c in codes],
            "matrix": matrix,
            "down_months": down_count,
        },
        "reason": None,
    }


def _fit_rbsa_weights(rp: pd.Series, factors_df: pd.DataFrame) -> dict[str, Any] | None:
    joined = pd.concat([rp.rename("p"), factors_df], axis=1, join="inner").dropna()
    if len(joined) < 12:
        return None
    y = joined["p"].values
    X = joined[list(factors_df.columns)].values
    k = X.shape[1]

    def loss(w: np.ndarray) -> float:
        return float(np.sum((y - X @ w) ** 2))

    res = minimize(
        loss,
        x0=np.ones(k) / k,
        bounds=[(0.0, 1.0)] * k,
        constraints=[{"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0)}],
        method="SLSQP",
    )
    if not res.success:
        return None
    y_hat = X @ res.x
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - float(np.sum((y - y_hat) ** 2)) / ss_tot if ss_tot > 1e-12 else 0.0
    return {
        "months": int(len(joined)),
        "weights_pct": {col: safe_round(float(res.x[i] * 100.0), 1) for i, col in enumerate(factors_df.columns)},
        "r_squared": safe_round(r2, 4),
    }


def compute_rbsa_style_drift(
    rp_m: pd.Series,
    amfi_series: dict[str, pd.Series],
) -> dict[str, Any]:
    """Returns-Based Style Analysis comparing trailing vs recent 18M factor exposures."""
    proxy_map = {"Large Cap (N100)": "147666", "Midcap 150": "147622", "Smallcap 250": "147623"}
    facs = {}
    for label, code in proxy_map.items():
        if code in amfi_series and not amfi_series[code].empty:
            facs[label] = monthly_returns_dec(amfi_series[code])
    if len(facs) < 3:
        return {"recent_18m": None, "prior_18m": None, "drift_detected": False, "reason": "missing TRI factor proxies"}

    fac_df = pd.DataFrame(facs).dropna()
    joined = pd.concat([rp_m.rename("p"), fac_df], axis=1, join="inner").dropna()
    if len(joined) < 18:
        return {"recent_18m": None, "prior_18m": None, "drift_detected": False, "reason": "history < 18m"}

    recent = _fit_rbsa_weights(joined["p"].iloc[-18:], joined[list(fac_df.columns)].iloc[-18:])
    prior = _fit_rbsa_weights(joined["p"].iloc[-36:-18], joined[list(fac_df.columns)].iloc[-36:-18]) if len(joined) >= 30 else None

    drift = False
    if recent and prior:
        max_shift = max(
            abs((recent["weights_pct"].get(k) or 0.0) - (prior["weights_pct"].get(k) or 0.0))
            for k in recent["weights_pct"]
        )
        drift = max_shift >= 15.0

    return {"recent_18m": recent, "prior_18m": prior, "drift_detected": drift, "reason": None}


def compute_cusum_drift(
    rp_m: pd.Series,
    rb_m: pd.Series,
    k_sigma: float = 0.5,
    h_sigma: float = 4.0,
) -> dict[str, Any]:
    """Normalized two-sided CUSUM monitor over standardized monthly active returns."""
    joined = pd.concat([rp_m.rename("p"), rb_m.rename("b")], axis=1, join="inner").dropna()
    n = len(joined)
    if n < 12:
        return {"months": n, "s_pos": None, "s_neg": None, "k_sigma": k_sigma, "h_sigma": h_sigma, "alert": False, "direction": "neutral", "reason": "insufficient overlapping months (<12)"}

    active = (joined["p"] - joined["b"]).values
    te_m = float(np.std(active, ddof=1))
    if te_m <= 1e-12:
        return {"months": n, "s_pos": 0.0, "s_neg": 0.0, "k_sigma": k_sigma, "h_sigma": h_sigma, "alert": False, "direction": "neutral", "reason": "zero tracking error"}

    z = active / te_m
    s_pos = 0.0
    s_neg = 0.0
    for val in z:
        s_pos = max(0.0, s_pos + float(val) - k_sigma)
        s_neg = max(0.0, s_neg - float(val) - k_sigma)

    alert = (s_pos > h_sigma) or (s_neg > h_sigma)
    direction = "outperformance" if s_pos > s_neg else ("underperformance" if s_neg > s_pos else "neutral")
    return {
        "months": int(n),
        "s_pos": safe_round(s_pos, 3),
        "s_neg": safe_round(s_neg, 3),
        "k_sigma": k_sigma,
        "h_sigma": h_sigma,
        "alert": bool(alert),
        "direction": direction if alert else "within_band",
        "reason": None,
    }


def compute_block_bootstrap_cone(
    port_m: pd.Series,
    current_corpus: float,
    monthly_sip: float,
    horizon_months: int = 36,
    block_length: int = 6,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Fixed-seed Moving Block Bootstrap (L=6m) simulating 36-month SIP terminal wealth distribution."""
    clean = port_m.dropna().values.astype(float)
    n = len(clean)
    if n < block_length * 2:
        return {
            "horizon_months": horizon_months,
            "block_length": block_length,
            "n_boot": 0,
            "seed": seed,
            "p10_inr": None,
            "p25_inr": None,
            "median_inr": None,
            "p75_inr": None,
            "p90_inr": None,
            "prob_reach_target_pct": None,
            "reason": "insufficient monthly history for block bootstrap",
        }

    rng = np.random.default_rng(seed)
    max_start = n - block_length
    n_blocks = int(math.ceil(horizon_months / block_length))
    starts = rng.integers(0, max_start + 1, size=(n_boot, n_blocks))

    block_offsets = np.arange(block_length)
    idx_matrix = (starts[:, :, None] + block_offsets[None, None, :]).reshape(n_boot, n_blocks * block_length)
    paths = clean[idx_matrix[:, :horizon_months]]

    # Simulate corpus evolution across horizon_months
    wealth = np.full(n_boot, float(current_corpus), dtype=float)
    for m_idx in range(horizon_months):
        wealth = (wealth + float(monthly_sip)) * (1.0 + paths[:, m_idx])

    return {
        "horizon_months": horizon_months,
        "block_length": block_length,
        "n_boot": n_boot,
        "seed": seed,
        "p10_inr": round(float(np.percentile(wealth, 10)), 0),
        "p25_inr": round(float(np.percentile(wealth, 25)), 0),
        "median_inr": round(float(np.percentile(wealth, 50)), 0),
        "p75_inr": round(float(np.percentile(wealth, 75)), 0),
        "p90_inr": round(float(np.percentile(wealth, 90)), 0),
        "paths_sample_count": int(n),
        "reason": None,
    }
