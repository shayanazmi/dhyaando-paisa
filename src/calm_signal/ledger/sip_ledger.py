"""Public-safe deterministic SIP holdings ledger (zero PII, autonomous 5th accrual)."""

from __future__ import annotations

import copy
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from calm_signal.settings import CONFIG_DIR, STAMP_DUTY_RATE


def get_nav_on_or_after(series: pd.Series, target_date: str) -> tuple[str, float] | None:
    """Resolve first trading day AMFI NAV strictly >= target_date."""
    if series.empty:
        return None
    sub = series.loc[series.index >= pd.Timestamp(target_date)]
    if sub.empty:
        return None
    dt = sub.index[0]
    return dt.strftime("%Y-%m-%d"), round(float(sub.iloc[0]), 4)


def _recompute_holding_totals(holding: dict[str, Any]) -> None:
    lots = sorted(holding.get("lots", []), key=lambda x: (x["date"], x["tx_id"]))
    seen_tx: set[str] = set()
    for lot in lots:
        tid = lot["tx_id"]
        if tid in seen_tx:
            raise ValueError(f"Duplicate tx_id {tid!r} detected in holding {holding.get('scheme_code')}")
        seen_tx.add(tid)
    holding["lots"] = lots
    holding["installments"] = len(lots)
    holding["total_units"] = round(sum(float(lot["units"]) for lot in lots), 4)
    holding["total_invested_net"] = round(sum(float(lot["net_inr"]) for lot in lots), 2)
    holding["total_invested_gross"] = round(sum(float(lot["gross_inr"]) for lot in lots), 2)


def load_seed_ledger(seed_path: Path | None = None, config_path: Path | None = None) -> dict[str, Any]:
    """Load clean, PII-free holdings seed and align fund metadata with portfolio_config.json."""
    s_path = seed_path or (CONFIG_DIR / "ledger_seed.json")
    c_path = config_path or (CONFIG_DIR / "portfolio_config.json")
    with open(s_path, "r", encoding="utf-8") as fh:
        seed = json.load(fh)
    with open(c_path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)

    cfg_map = {str(f["scheme_code"]): f for f in cfg.get("funds", [])}
    ledger = copy.deepcopy(seed)
    for code, holding in ledger.get("holdings", {}).items():
        if code in cfg_map:
            holding["short_name"] = cfg_map[code]["short_name"]
            holding["category"] = cfg_map[code]["category"]
            holding["monthly_sip_inr"] = float(cfg_map[code]["monthly_sip_inr"])
            holding["sip_day"] = int(cfg_map[code]["sip_day"])
            holding["active"] = bool(cfg_map[code]["active"])
            holding["status"] = cfg_map[code]["status"]
        _recompute_holding_totals(holding)
    return ledger


def sync_autonomous_sips(
    ledger: dict[str, Any],
    amfi_series: dict[str, pd.Series],
    as_of_date: date | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Accrue deterministic scheduled SIP installments (`auto_sip_est`) when calendar >= sip_day."""
    today_dt = as_of_date or date.today()
    out = copy.deepcopy(ledger)
    events: list[dict[str, Any]] = []

    for code, holding in out.get("holdings", {}).items():
        if not holding.get("active", False):
            continue
        sip_amt = float(holding.get("monthly_sip_inr", 0.0))
        if sip_amt <= 0:
            continue
        series = amfi_series.get(code)
        if series is None or series.empty:
            continue

        lots = holding.get("lots", [])
        existing_yms = {lot["date"][:7] for lot in lots}
        if not lots:
            start_dt = str(holding.get("start_date") or "").strip()
            if len(start_dt) < 7:
                continue
            last_seed_ym = start_dt[:7]
        else:
            last_seed_ym = max(lot["date"][:7] for lot in lots)
        latest_nav_date = series.index[-1].date()
        end_ym = min(today_dt, latest_nav_date + timedelta(days=5)).strftime("%Y-%m")
        sip_day = int(holding.get("sip_day", 5))

        for ym in pd.period_range(last_seed_ym, end_ym, freq="M").astype(str):
            if ym in existing_yms:
                continue
            y, m = map(int, ym.split("-"))
            sched_dt = date(y, m, min(sip_day, 28))
            if today_dt < sched_dt:
                continue
            resolved = get_nav_on_or_after(series, sched_dt.isoformat())
            if resolved is None:
                continue
            allot_date, nav_val = resolved
            net_inr = round(sip_amt * (1.0 - STAMP_DUTY_RATE), 2)
            units = round(net_inr / nav_val, 4)
            new_lot = {
                "tx_id": f"{code}:{ym}:sip",
                "date": allot_date,
                "gross_inr": round(sip_amt, 2),
                "net_inr": net_inr,
                "nav": round(nav_val, 4),
                "units": units,
                "provenance": "auto_sip_est",
            }
            holding["lots"].append(new_lot)
            existing_yms.add(ym)
            events.append({"scheme_code": code, **new_lot})

        _recompute_holding_totals(holding)

    return out, events
