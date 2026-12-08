"""Core quant primitives: bracketed XIRR, CAGR, drawdowns, rolling SIP, CAPM/capture."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from calm_signal.settings import DAY_COUNT

MIN_XIRR_TENURE_DAYS = 180


def safe_round(val: float | None, digits: int = 4) -> float | None:
    """Round finite numbers cleanly; map NaN/Inf to None."""
    if val is None:
        return None
    f = float(val)
    if not math.isfinite(f):
        return None
    return round(f, digits)


def month_end_actual(series: pd.Series) -> pd.Series:
    """Return actual last trading-day value in each calendar month."""
    return series.resample("ME").last().dropna()


def monthly_returns_dec(series: pd.Series) -> pd.Series:
    """Return monthly decimal returns indexed by Period('M')."""
    me = month_end_actual(series)
    ret = me.pct_change().dropna()
    ret.index = ret.index.to_period("M")
    return ret


def compute_cagr_between(v_start: float, v_end: float, d_start: pd.Timestamp, d_end: pd.Timestamp) -> float | None:
    days = (d_end - d_start).days
    if days <= 0 or v_start <= 0 or v_end <= 0:
        return None
    return float(((v_end / v_start) ** (DAY_COUNT / days) - 1.0) * 100.0)


def period_return_pct(series: pd.Series, days_back: int) -> float | None:
    """Compute simple/annualized point-to-point total return over `days_back` calendar days."""
    if series is None or len(series) < 2:
        return None
    end_dt = series.index[-1]
    end_val = float(series.iloc[-1])
    target = end_dt - pd.Timedelta(days=days_back)
    if target < series.index[0]:
        return None
    sub = series.loc[series.index <= target]
    if sub.empty:
        return None
    start_val = float(sub.iloc[-1])
    if start_val <= 0:
        return None
    return safe_round((end_val / start_val - 1.0) * 100.0, 2)


def solve_xirr_guarded(cashflows: list[tuple[pd.Timestamp, float]]) -> float | None:
    """Solve annualized XIRR (%) via multi-bracket Brent root finding; return None cleanly if undefined."""
    if len(cashflows) < 2:
        return None
    pos = any(cf > 0 for _, cf in cashflows)
    neg = any(cf < 0 for _, cf in cashflows)
    if not (pos and neg):
        return None

    d0 = cashflows[0][0]
    exps = np.array([(d - d0).days / DAY_COUNT for d, _ in cashflows], dtype=float)
    cfs = np.array([float(cf) for _, cf in cashflows], dtype=float)
    if np.all(exps == 0):
        return None

    def npv(rate: float) -> float:
        base = 1.0 + rate
        if base <= 0:
            return float("inf")
        return float(np.sum(cfs / (base**exps)))

    brackets = [(-0.95, 5.0), (-0.999, 20.0), (-0.9999, 100.0)]
    for lo, hi in brackets:
        try:
            f_lo = npv(lo)
            f_hi = npv(hi)
            if math.isfinite(f_lo) and math.isfinite(f_hi) and f_lo * f_hi <= 0:
                root = float(brentq(npv, lo, hi, xtol=1e-7))
                if math.isfinite(root):
                    return safe_round(root * 100.0, 2)
        except Exception:
            continue
    return None


def compute_drawdown_stats(series: pd.Series, full_series: pd.Series | None = None) -> dict[str, Any]:
    """Compute peak-to-trough drawdown depth, duration, and recovery timing."""
    if series is None or len(series) < 2:
        return {
            "depth_pct": None,
            "peak_date": None,
            "trough_date": None,
            "recovery_date": None,
            "recovery_days": None,
            "trough_to_recovery_days": None,
        }
    running_max = series.cummax()
    dd = (series / running_max - 1.0) * 100.0
    trough_dt = dd.idxmin()
    depth_pct = float(dd.loc[trough_dt])
    if abs(depth_pct) < 1e-12:
        return {
            "depth_pct": 0.0,
            "peak_date": series.index[0].strftime("%Y-%m-%d"),
            "trough_date": series.index[0].strftime("%Y-%m-%d"),
            "recovery_date": series.index[0].strftime("%Y-%m-%d"),
            "recovery_days": 0,
            "trough_to_recovery_days": 0,
        }
    peak_dt = series.loc[:trough_dt].idxmax()
    peak_val = float(series.loc[peak_dt])

    scan_series = full_series if full_series is not None else series
    post_trough = scan_series.loc[trough_dt:]
    recovered = post_trough[post_trough >= peak_val]
    if len(recovered) > 0:
        rec_dt = recovered.index[0]
        rec_str = rec_dt.strftime("%Y-%m-%d")
        rec_days = int((rec_dt - peak_dt).days)
        t2r_days = int((rec_dt - trough_dt).days)
    else:
        rec_str = None
        rec_days = None
        t2r_days = None

    return {
        "depth_pct": safe_round(depth_pct, 2),
        "peak_date": peak_dt.strftime("%Y-%m-%d"),
        "trough_date": trough_dt.strftime("%Y-%m-%d"),
        "recovery_date": rec_str,
        "recovery_days": rec_days,
        "trough_to_recovery_days": t2r_days,
    }


def monthly_rolling_sip_xirr(series: pd.Series, months: int) -> pd.Series:
    """Compute monthly rolling SIP XIRR distribution over a `months`-month SIP window."""
    me = month_end_actual(series)
    if len(me) <= months:
        return pd.Series(dtype=float)
    dates = me.index
    vals = me.values.astype(float)
    installment = 1000.0

    out_idx: list[pd.Period] = []
    out_vals: list[float] = []
    for k in range(months, len(me)):
        cashflows: list[tuple[pd.Timestamp, float]] = []
        total_units = 0.0
        for j in range(k - months, k):
            if vals[j] <= 0:
                continue
            total_units += installment / vals[j]
            cashflows.append((dates[j], -installment))
        cashflows.append((dates[k], total_units * vals[k]))
        xirr_val = solve_xirr_guarded(cashflows)
        if xirr_val is not None:
            out_idx.append(dates[k].to_period("M"))
            out_vals.append(xirr_val)
    return pd.Series(out_vals, index=pd.PeriodIndex(out_idx, freq="M"), dtype=float)


def summarize_rolling(roll_s: pd.Series, bench_roll: pd.Series | None = None) -> dict[str, Any]:
    """Summarize rolling return distribution (min, p25, median, p75, max, % negative, % beat bench)."""
    clean = roll_s.dropna() if roll_s is not None else pd.Series(dtype=float)
    if clean.empty:
        return {
            "window_count": 0,
            "worst_pct": None,
            "p25_pct": None,
            "median_pct": None,
            "p75_pct": None,
            "best_pct": None,
            "pct_windows_negative": None,
            "pct_beat_benchmark": None,
        }
    arr = clean.values.astype(float)
    pct_beat: float | None = None
    if bench_roll is not None and not bench_roll.dropna().empty:
        joined = pd.concat([clean.rename("f"), bench_roll.dropna().rename("b")], axis=1, join="inner")
        if not joined.empty:
            pct_beat = safe_round(float((joined["f"] > joined["b"]).mean() * 100.0), 1)
    return {
        "window_count": int(len(arr)),
        "worst_pct": safe_round(float(np.min(arr)), 2),
        "p25_pct": safe_round(float(np.percentile(arr, 25, method="linear")), 2),
        "median_pct": safe_round(float(np.median(arr)), 2),
        "p75_pct": safe_round(float(np.percentile(arr, 75, method="linear")), 2),
        "best_pct": safe_round(float(np.max(arr)), 2),
        "pct_windows_negative": safe_round(float(np.mean(arr < 0.0) * 100.0), 1),
        "pct_beat_benchmark": pct_beat,
    }


def get_horizon_cagr(series: pd.Series, years: int) -> float | None:
    """Return annualized point-to-point CAGR (%) over `years`, or None if insufficient history."""
    if series is None or len(series) < 2:
        return None
    end_dt = series.index[-1]
    target = end_dt - pd.DateOffset(years=years)
    if target < series.index[0]:
        return None
    sub = series.loc[series.index <= target]
    if sub.empty:
        return None
    return safe_round(compute_cagr_between(float(sub.iloc[-1]), float(series.iloc[-1]), sub.index[-1], end_dt), 2)
