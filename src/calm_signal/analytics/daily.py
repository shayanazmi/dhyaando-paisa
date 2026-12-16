"""Daily Pulse, lazy 5-year History Series, and Data Health builders."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from calm_signal.analytics.quant_core import (
    MIN_XIRR_TENURE_DAYS,
    compute_drawdown_stats,
    period_return_pct,
    safe_round,
    solve_xirr_guarded,
)
from calm_signal.ledger.sip_ledger import compute_holding_valuation
from calm_signal.settings import ist_today_date, utc_now_iso


def _build_live_regime_block(yf_dfs: dict[str, pd.DataFrame]) -> dict[str, Any]:
    block: dict[str, Any] = {
        "clock_note": "Yahoo Finance closing/intraday reference; never subtracted from AMFI EOD NAVs.",
    }
    for key, ticker in (("nifty50_yf", "^NSEI"), ("india_vix_yf", "^INDIAVIX")):
        df = yf_dfs.get(ticker)
        if df is None or len(df) < 2:
            block[key] = {"ticker": ticker, "as_of_date": None, "close": None, "day_pct": None}
            continue
        closes = pd.to_numeric(df["Close"], errors="coerce").dropna()
        if len(closes) < 2:
            block[key] = {"ticker": ticker, "as_of_date": None, "close": None, "day_pct": None}
            continue
        latest = float(closes.iloc[-1])
        prev = float(closes.iloc[-2])
        dt_val = str(df.loc[closes.index[-1], "Date"])[:10]
        block[key] = {
            "ticker": ticker,
            "as_of_date": dt_val,
            "close": safe_round(latest, 2),
            "day_pct": safe_round((latest / prev - 1.0) * 100.0, 2) if prev > 0 else None,
        }

    vix_close = block.get("india_vix_yf", {}).get("close")
    if vix_close is None:
        vix_regime = "unavailable"
    elif vix_close < 15.0:
        vix_regime = "calm"
    elif vix_close <= 22.0:
        vix_regime = "elevated"
    else:
        vix_regime = "fear"
    block["vix_regime"] = vix_regime
    return block


def build_daily_pulse(
    ledger: dict[str, Any],
    amfi_series: dict[str, pd.Series],
    yf_dfs: dict[str, pd.DataFrame],
    config: dict[str, Any],
    due_reminders: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build daily_pulse.json payload strictly aligned on common AMFI valuation date."""
    holdings: dict[str, Any] = ledger.get("holdings", {})
    held_keys = [
        k for k, h in holdings.items()
        if str(h.get("scheme_code") or k.split("::")[0]) in amfi_series
        and not amfi_series[str(h.get("scheme_code") or k.split("::")[0])].empty
    ]
    if not held_keys:
        raise ValueError("Cannot build daily_pulse: no AMFI series loaded for held funds")

    common_amfi_date = min(
        amfi_series[str(holdings[k].get("scheme_code") or k.split("::")[0])].index[-1].strftime("%Y-%m-%d")
        for k in held_keys
    )
    cfg_map = {str(f.get("position_key") or f["scheme_code"]): f for f in config.get("funds", [])}
    cfg_by_code = {str(f["scheme_code"]): f for f in config.get("funds", [])}
    alerts_cfg = config.get("alerts", {})
    goal_cfg = config.get("goal", {})

    funds_out: dict[str, Any] = {}
    all_cashflows: list[tuple[pd.Timestamp, float]] = []
    recent_sip_lots: list[dict[str, Any]] = []
    coverages: set[str] = set()
    cost_known_flags: list[bool] = []
    reconciliation_summary: list[dict[str, Any]] = []

    for key in held_keys:
        h = holdings[key]
        code = str(h.get("scheme_code") or key.split("::")[0])
        cfg_f = cfg_map.get(key) or cfg_by_code.get(code, {})
        series = amfi_series[code].loc[:common_amfi_date]
        if series.empty:
            raise ValueError(f"Cannot build daily_pulse: {code} has no NAV on or before {common_amfi_date}")
        latest_nav = float(series.iloc[-1])
        prev_nav = float(series.iloc[-2]) if len(series) >= 2 else latest_nav

        val = compute_holding_valuation(h, latest_nav, prev_nav, common_amfi_date)
        units = val["units"]
        invested = val["invested"]
        current = val["current"]
        prev_val = val["prev_val"]
        day_inr = round(current - prev_val, 2)
        day_pct = ((latest_nav / prev_nav) - 1.0) * 100.0 if prev_nav > 0 else 0.0
        pnl = round(current - invested, 2) if invested is not None else None
        pnl_pct = (pnl / invested * 100.0) if (invested and invested > 0 and pnl is not None) else None

        cov = val["history_coverage"]
        coverages.add(cov)
        cost_known_flags.append(invested is not None)

        first_dt = date.fromisoformat(val["tracking_start_date"])
        tenure_days = (date.fromisoformat(common_amfi_date) - first_dt).days
        cfs = [(pd.Timestamp(dt_s), amt) for dt_s, amt in val["cashflows"]]

        if cov == "snapshot_only":
            xirr_suppressed = True
            xirr_pct = None
        elif cov == "since_tracking_start":
            xirr_suppressed = tenure_days < 7
            xirr_pct = None if xirr_suppressed else solve_xirr_guarded(cfs + [(pd.Timestamp(common_amfi_date), current)])
        else:
            xirr_suppressed = tenure_days < MIN_XIRR_TENURE_DAYS
            xirr_pct = None if xirr_suppressed else solve_xirr_guarded(cfs + [(pd.Timestamp(common_amfi_date), current)])

        if cov != "snapshot_only":
            all_cashflows.extend(cfs)

        for lot in val["visible_lots"][-3:]:
            recent_sip_lots.append(
                {
                    "scheme_code": code,
                    "short_name": h.get("short_name", cfg_f.get("short_name", code)),
                    "date": lot["date"],
                    "net_inr": float(lot["net_inr"]),
                    "nav": float(lot["nav"]),
                    "units": float(lot["units"]),
                    "provenance": lot.get("provenance", "seed_verified"),
                }
            )

        recons = h.get("reconciliation_snapshots") or []
        if recons:
            latest_rec = recons[-1]
            reconciliation_summary.append({
                "position_key": key,
                "scheme_code": code,
                "short_name": h.get("short_name", cfg_f.get("short_name", code)),
                "observed_units": latest_rec.get("observed_units"),
                "tracked_units": units,
                "delta_units": round(float(latest_rec.get("observed_units") or 0.0) - units, 4),
                "as_of_date": latest_rec.get("as_of_date"),
            })

        s_52w = series.loc[series.index >= (series.index[-1] - pd.Timedelta(days=365))]
        dd_52w = ((latest_nav / float(s_52w.max())) - 1.0) * 100.0 if not s_52w.empty else 0.0
        dd_full = ((latest_nav / float(series.max())) - 1.0) * 100.0 if not series.empty else 0.0
        dd_stats = compute_drawdown_stats(series)

        tri_code = cfg_f.get("tri_proxy")
        tri_s = amfi_series.get(str(tri_code)) if tri_code else None
        tri_1y = period_return_pct(tri_s.loc[:common_amfi_date], 365) if tri_s is not None else None
        fund_1y = period_return_pct(series, 365)
        alpha_1y = safe_round(fund_1y - tri_1y, 2) if (fund_1y is not None and tri_1y is not None) else None

        funds_out[key] = {
            "position_key": key,
            "scheme_code": code,
            "folio_ref": h.get("folio_ref", ""),
            "holding_mode": h.get("holding_mode", "soa"),
            "short_name": h.get("short_name", cfg_f.get("short_name", code)),
            "full_name": cfg_f.get("full_name", h.get("short_name", code)),
            "category": h.get("category", cfg_f.get("category", "")),
            "status": h.get("status", cfg_f.get("status", "active")),
            "active": bool(h.get("active", True)),
            "monthly_sip_inr": float(h.get("monthly_sip_inr", 0.0)),
            "sip_day": int(h.get("sip_day", cfg_f.get("sip_day", 5))),
            "target_corpus_pct": float(cfg_f.get("target_corpus_pct", 0.0)),
            "units": units,
            "units_estimated": val["units_estimated"],
            "derived_nav": val["derived_nav"],
            "derived_nav_date": val["derived_nav_date"],
            "latest_nav": round(latest_nav, 4),
            "invested": invested,
            "current": current,
            "prev_value": prev_val,
            "pnl": pnl,
            "pnl_pct": safe_round(pnl_pct, 2) if pnl_pct is not None else None,
            "day_inr": day_inr,
            "day_pct": safe_round(day_pct, 2),
            "weight_pct": 0.0,
            "tenure_days": tenure_days,
            "history_coverage": cov,
            "tracking_start_date": val["tracking_start_date"],
            "xirr_pct": xirr_pct,
            "xirr_suppressed": xirr_suppressed,
            "drawdown_52w_pct": safe_round(dd_52w, 2),
            "drawdown_full_curr_pct": safe_round(dd_full, 2),
            "max_dd_full_pct": dd_stats.get("depth_pct"),
            "tri_proxy": str(tri_code) if tri_code else None,
            "ret_1y_pct": fund_1y,
            "tri_1y_pct": tri_1y,
            "alpha_1y_pct": alpha_1y,
        }

    all_cost_known = all(cost_known_flags) and len(cost_known_flags) > 0
    any_cost_known = any(cost_known_flags)
    cost_basis_status = "complete" if all_cost_known else ("partial" if any_cost_known else "unavailable")

    total_invested = round(sum(float(f["invested"]) for f in funds_out.values() if f["invested"] is not None), 2)
    total_current = round(sum(f["current"] for f in funds_out.values()), 2)
    total_prev = round(sum(f["prev_value"] for f in funds_out.values()), 2)
    total_pnl = round(total_current - total_invested, 2) if all_cost_known else 0.0
    total_day_inr = round(total_current - total_prev, 2)
    total_day_pct = (total_day_inr / total_prev * 100.0) if total_prev > 0 else 0.0
    total_pnl_pct = (total_pnl / total_invested * 100.0) if (all_cost_known and total_invested > 0) else 0.0

    for f in funds_out.values():
        f["weight_pct"] = safe_round((f["current"] / total_current) * 100.0, 2) if total_current > 0 else 0.0

    if coverages == {"full_verified"}:
        xirr_scope = "full_verified"
        port_xirr = solve_xirr_guarded(all_cashflows + [(pd.Timestamp(common_amfi_date), total_current)])
    elif "since_tracking_start" in coverages or ("full_verified" in coverages and coverages != {"full_verified"}):
        xirr_scope = "since_tracking_start"
        port_xirr = solve_xirr_guarded(all_cashflows + [(pd.Timestamp(common_amfi_date), total_current)]) if all_cashflows else None
    else:
        xirr_scope = "unavailable_snapshot_only"
        port_xirr = None

    target_corpus = float(goal_cfg.get("target_corpus_inr", 136000))

    # Pair-wise benchmark attribution vs Nifty 50 TRI proxy (120716)
    tri50_s = amfi_series.get("120716")
    bench_block: dict[str, Any] = {}
    if tri50_s is not None and len(tri50_s) >= 2:
        pair_dt = min(common_amfi_date, tri50_s.index[-1].strftime("%Y-%m-%d"))
        tri_cut = tri50_s.loc[:pair_dt]
        if len(tri_cut) >= 2:
            tri_day = ((float(tri_cut.iloc[-1]) / float(tri_cut.iloc[-2])) - 1.0) * 100.0
            p_curr = sum(
                funds_out[k]["units"] * float(amfi_series[funds_out[k]["scheme_code"]].loc[:pair_dt].iloc[-1])
                for k in funds_out
                if not amfi_series[funds_out[k]["scheme_code"]].loc[:pair_dt].empty
            )
            p_prev = sum(
                funds_out[k]["units"] * float(amfi_series[funds_out[k]["scheme_code"]].loc[:pair_dt].iloc[-2])
                for k in funds_out
                if len(amfi_series[funds_out[k]["scheme_code"]].loc[:pair_dt]) >= 2
            )
            p_day = ((p_curr / p_prev) - 1.0) * 100.0 if p_prev > 0 else 0.0
            bench_block["nifty50_tri"] = {
                "scheme_code": "120716",
                "name": "UTI Nifty 50 Index Direct Growth [TRI Proxy]",
                "as_of_date": tri_cut.index[-1].strftime("%Y-%m-%d"),
                "day_pct": safe_round(tri_day, 2),
                "portfolio_same_date_day_pct": safe_round(p_day, 2),
                "alpha_1d_pct": safe_round(p_day - tri_day, 2),
                "ret_1y_pct": period_return_pct(tri_cut, 365),
            }

    live_regime = _build_live_regime_block(yf_dfs)

    # Deterministic Calm Signal rules
    signals: list[dict[str, Any]] = []
    drop_watch = float(alerts_cfg.get("daily_drop_watch_pct", -1.5))
    dd_watch = float(alerts_cfg.get("drawdown_watch_pct", -10.0))
    dd_review = float(alerts_cfg.get("drawdown_review_pct", -20.0))

    if total_day_pct <= drop_watch:
        signals.append({
            "id": "sig_daily_drop",
            "severity": "watch",
            "title": f"Daily portfolio move {total_day_pct:+.2f}% breached {drop_watch:.1f}% watch band",
            "metric_key": "portfolio.day_pct",
            "explanation_id": "exp_daily_move",
        })
    else:
        signals.append({
            "id": "sig_daily_calm",
            "severity": "calm",
            "title": f"Daily session within normal range ({total_day_pct:+.2f}%)",
            "metric_key": "portfolio.day_pct",
            "explanation_id": "exp_daily_move",
        })

    worst_dd = min((f["drawdown_full_curr_pct"] or 0.0) for f in funds_out.values())
    if worst_dd <= dd_review:
        signals.append({
            "id": "sig_drawdown_review",
            "severity": "review",
            "title": f"At least one holding is in {worst_dd:.1f}% drawdown from peak",
            "metric_key": "drawdown",
            "explanation_id": "exp_drawdown_regime",
        })
    elif worst_dd <= dd_watch:
        signals.append({
            "id": "sig_drawdown_watch",
            "severity": "watch",
            "title": f"Holding drawdown watch active (deepest {worst_dd:.1f}%)",
            "metric_key": "drawdown",
            "explanation_id": "exp_drawdown_regime",
        })

    recent_sip_lots.sort(key=lambda x: x["date"], reverse=True)
    return {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "common_amfi_date": common_amfi_date,
        "portfolio": {
            "invested": total_invested,
            "current": total_current,
            "prev_value": total_prev,
            "pnl": total_pnl,
            "pnl_pct": safe_round(total_pnl_pct, 2),
            "day_inr": total_day_inr,
            "day_pct": safe_round(total_day_pct, 2),
            "xirr_pct": port_xirr,
            "xirr_scope": xirr_scope,
            "cost_basis_status": cost_basis_status,
            "monthly_sip_total_inr": round(sum(f["monthly_sip_inr"] for f in funds_out.values() if f["active"]), 2),
            "target_corpus_inr": target_corpus,
            "progress_pct": safe_round((total_current / target_corpus) * 100.0, 2) if target_corpus > 0 else 0.0,
        },
        "due_reminders": due_reminders or [],
        "reconciliation_summary": reconciliation_summary,
        "funds": funds_out,
        "benchmarks": bench_block,
        "live_regime": live_regime,
        "recent_sip_lots": recent_sip_lots[:10],
        "signals": signals,
    }


def build_history_series(
    daily_pulse: dict[str, Any],
    amfi_series: dict[str, pd.Series],
    yf_dfs: dict[str, pd.DataFrame],
    years: int = 5,
) -> dict[str, Any]:
    """Build lazy-loaded bounded 5-year daily indexed chart series (<= 1.5 MB uncompressed)."""
    common_date = daily_pulse["common_amfi_date"]
    end_ts = pd.Timestamp(common_date)
    start_ts = end_ts - pd.DateOffset(years=years)

    tri50 = amfi_series.get("120716")
    valid_series: dict[str, pd.Series] = {}
    for k, f_row in daily_pulse["funds"].items():
        sc = str(f_row.get("scheme_code") or k.split("::")[0])
        if sc in amfi_series:
            valid_series[k] = amfi_series[sc].loc[start_ts:common_date]
    if not valid_series:
        raise ValueError("No fund series available for history_series")

    # Build normalized weighted portfolio index using current fund weights across common intersection or ffill
    df_nav = pd.DataFrame(valid_series).sort_index().ffill()
    df_nav = df_nav.dropna()
    if df_nav.empty:
        df_nav = pd.DataFrame(valid_series).sort_index().ffill().bfill()

    weights = {c: (daily_pulse["funds"][c]["weight_pct"] / 100.0) for c in df_nav.columns}
    w_sum = sum(weights.values()) or 1.0
    norm_weights = {c: weights[c] / w_sum for c in df_nav.columns}

    # Rebase each fund to 100 at start of window
    rebased = pd.DataFrame(index=df_nav.index)
    for c in df_nav.columns:
        base = float(df_nav[c].iloc[0])
        rebased[c] = (df_nav[c] / base) * 100.0 if base > 0 else 100.0

    port_idx = sum(rebased[c] * norm_weights[c] for c in df_nav.columns)
    running_max = port_idx.cummax()
    dd_pct = (port_idx / running_max - 1.0) * 100.0

    if tri50 is not None and not tri50.empty:
        tri_aligned = tri50.reindex(df_nav.index, method="ffill").bfill()
        tri_base = float(tri_aligned.iloc[0]) if len(tri_aligned) else 100.0
        tri_idx = (tri_aligned / tri_base) * 100.0 if tri_base > 0 else pd.Series(100.0, index=df_nav.index)
    else:
        tri_idx = pd.Series([None] * len(df_nav.index), index=df_nav.index)

    vix_df = yf_dfs.get("^INDIAVIX")
    if vix_df is not None and not vix_df.empty:
        vix_s = pd.Series(
            pd.to_numeric(vix_df["Close"], errors="coerce").values,
            index=pd.to_datetime(vix_df["Date"]),
        ).dropna()
        vix_aligned = vix_s.reindex(df_nav.index, method="ffill")
    else:
        vix_aligned = pd.Series([None] * len(df_nav.index), index=df_nav.index)

    dates_list = [d.strftime("%Y-%m-%d") for d in df_nav.index]
    max_dd_pos = int(dd_pct.values.argmin())
    event_pins = [
        {
            "date": dates_list[-1],
            "label": "Latest Valuation",
            "explanation_id": "exp_daily_move",
            "kind": "latest",
        },
        {
            "date": dates_list[max_dd_pos],
            "label": "5Y Max Drawdown",
            "explanation_id": "exp_drawdown_regime",
            "kind": "drawdown",
        },
    ]

    fund_series_indexed = {
        c: [safe_round(v, 2) for v in rebased[c].values]
        for c in df_nav.columns
    }

    return {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "window_years": years,
        "dates": dates_list,
        "portfolio_indexed": [safe_round(v, 2) for v in port_idx.values],
        "nifty50_tri_indexed": [safe_round(v, 2) if pd.notna(v) else None for v in tri_idx.values],
        "india_vix": [safe_round(v, 2) if pd.notna(v) else None for v in vix_aligned.values],
        "drawdown_pct": [safe_round(v, 2) for v in dd_pct.values],
        "fund_series_indexed": fund_series_indexed,
        "event_pins": event_pins,
    }


def build_health_snapshot(
    amfi_status: dict[str, Any],
    yf_status: dict[str, Any],
    rss_status: dict[str, Any],
    llm_status: dict[str, Any],
    qual_meta: dict[str, Any],
    config: dict[str, Any],
    bundle_metrics: dict[str, Any],
    today_ist: date | None = None,
) -> dict[str, Any]:
    """Build health.json reporting upstream provider health, bundle sizes, and >100d metadata freshness."""
    ref_today = today_ist or ist_today_date()
    updated_str = str(qual_meta.get("metadata_updated_at", config.get("snapshot_date", ref_today.isoformat())))
    updated_dt = date.fromisoformat(updated_str[:10])
    age_days = max(0, (ref_today - updated_dt).days)
    stale_thresh = int(config.get("alerts", {}).get("qual_meta_stale_days", 100))

    providers = {
        "amfi": amfi_status,
        "yfinance": yf_status,
        "rss": rss_status,
        "nvidia_nim": llm_status,
    }
    degraded = any(p.get("status") in ("degraded", "failed") for p in (amfi_status, yf_status, rss_status))
    return {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "overall_status": "degraded" if degraded else "healthy",
        "providers": providers,
        "qual_meta_freshness": {
            "metadata_updated_at": updated_dt.isoformat(),
            "age_days": age_days,
            "stale_threshold_days": stale_thresh,
            "is_stale": age_days > stale_thresh,
        },
        "bundle_metrics": bundle_metrics,
    }
