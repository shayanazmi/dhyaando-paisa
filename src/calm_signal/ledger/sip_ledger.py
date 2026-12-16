"""Public-safe deterministic SIP holdings ledger (zero PII, autonomous 5th accrual)."""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from calm_signal.settings import CONFIG_DIR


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
    snap = holding.get("opening_snapshot")
    if isinstance(snap, dict) and snap.get("units") is not None:
        snap_dt = str(snap.get("as_of_date") or "")[:10]
        post_lots = [lot for lot in lots if str(lot.get("date") or "")[:10] > snap_dt]
        holding["total_units"] = round(float(snap["units"]) + sum(float(lot["units"]) for lot in post_lots), 4)
        snap_cost = snap.get("cost_inr")
        if snap_cost is not None:
            holding["total_invested_net"] = round(float(snap_cost) + sum(float(lot["net_inr"]) for lot in post_lots), 2)
            holding["total_invested_gross"] = round(float(snap_cost) + sum(float(lot["gross_inr"]) for lot in post_lots), 2)
        else:
            holding["total_invested_net"] = round(sum(float(lot["net_inr"]) for lot in post_lots), 2)
            holding["total_invested_gross"] = round(sum(float(lot["gross_inr"]) for lot in post_lots), 2)
    else:
        holding["total_units"] = round(sum(float(lot["units"]) for lot in lots), 4)
        holding["total_invested_net"] = round(sum(float(lot["net_inr"]) for lot in lots), 2)
        holding["total_invested_gross"] = round(sum(float(lot["gross_inr"]) for lot in lots), 2)


def compute_holding_valuation(
    holding: dict[str, Any],
    latest_nav: float,
    prev_nav: float,
    common_amfi_date: str,
) -> dict[str, Any]:
    """Compute units, cost basis, market value, cashflows, and history coverage without inventing lots."""
    snap = holding.get("opening_snapshot") if isinstance(holding.get("opening_snapshot"), dict) else None
    all_lots = [lot for lot in holding.get("lots", []) if str(lot.get("date") or "")[:10] <= common_amfi_date]

    if snap is not None:
        snap_dt = str(snap.get("as_of_date") or common_amfi_date)[:10]
        post_lots = [lot for lot in all_lots if str(lot.get("date") or "")[:10] > snap_dt]
        snap_units = snap.get("units")
        if snap_units is not None:
            units = round(float(snap_units) + sum(float(lot["units"]) for lot in post_lots), 4)
            current = round(units * latest_nav, 2)
            prev_val = round(units * prev_nav, 2)
        else:
            base_val = float(snap.get("value_inr") or 0.0)
            post_units = round(sum(float(lot["units"]) for lot in post_lots), 4)
            units = post_units
            current = round(base_val + post_units * latest_nav, 2)
            prev_val = round(base_val + post_units * prev_nav, 2)

        snap_cost = snap.get("cost_inr")
        invested: float | None = (
            round(float(snap_cost) + sum(float(lot["net_inr"]) for lot in post_lots), 2)
            if snap_cost is not None
            else None
        )
        open_val = float(snap.get("value_inr") or (float(snap_units) * latest_nav if snap_units is not None else 0.0))
        if post_lots and open_val > 0:
            coverage = "since_tracking_start"
            tracking_start = snap_dt
            cashflows = [(snap_dt, -open_val)] + [
                (str(lot["date"])[:10], -float(lot["net_inr"])) for lot in post_lots
            ]
        else:
            coverage = "snapshot_only"
            tracking_start = snap_dt
            cashflows = []
        return {
            "units": units,
            "invested": invested,
            "current": current,
            "prev_val": prev_val,
            "history_coverage": coverage,
            "tracking_start_date": tracking_start,
            "cashflows": cashflows,
            "visible_lots": post_lots,
            "units_estimated": bool(snap.get("units_estimated", False)),
            "derived_nav": snap.get("derived_nav"),
            "derived_nav_date": snap.get("derived_nav_date"),
        }

    units = round(sum(float(lot["units"]) for lot in all_lots), 4)
    invested = round(sum(float(lot["net_inr"]) for lot in all_lots), 2)
    current = round(units * latest_nav, 2)
    prev_val = round(units * prev_nav, 2)
    tracking_start = str(all_lots[0]["date"])[:10] if all_lots else common_amfi_date
    cashflows = [(str(lot["date"])[:10], -float(lot["net_inr"])) for lot in all_lots]
    return {
        "units": units,
        "invested": invested,
        "current": current,
        "prev_val": prev_val,
        "history_coverage": "full_verified" if all_lots else "snapshot_only",
        "tracking_start_date": tracking_start,
        "cashflows": cashflows,
        "visible_lots": all_lots,
        "units_estimated": False,
        "derived_nav": None,
        "derived_nav_date": None,
    }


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
    for key, holding in ledger.get("holdings", {}).items():
        code = str(holding.get("scheme_code") or key.split("::")[0])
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
    """Emit non-mutating SIP reminders when expected sip_day passes without creating speculative lots."""
    today_dt = as_of_date or date.today()
    out = copy.deepcopy(ledger)
    reminders: list[dict[str, Any]] = []
    curr_ym = today_dt.strftime("%Y-%m")

    for key, holding in out.get("holdings", {}).items():
        if not holding.get("active", False):
            continue
        sip_amt = float(holding.get("monthly_sip_inr", 0.0))
        if sip_amt <= 0:
            continue
        code = str(holding.get("scheme_code") or key.split("::")[0])
        series = amfi_series.get(code)
        if series is None or series.empty:
            continue

        skipped = set(holding.get("skipped_yms") or [])
        if curr_ym in skipped or holding.get("dismissed_ym") == curr_ym:
            continue

        lots = holding.get("lots", [])
        existing_yms = {str(lot.get("date") or "")[:7] for lot in lots}
        if curr_ym in existing_yms:
            continue

        sip_day = max(1, min(28, int(holding.get("sip_day", 5))))
        sched_dt = date(today_dt.year, today_dt.month, sip_day)
        if today_dt < sched_dt:
            continue

        snap = holding.get("opening_snapshot")
        if isinstance(snap, dict) and snap.get("as_of_date"):
            try:
                if (today_dt - date.fromisoformat(str(snap["as_of_date"])[:10])).days < 14:
                    continue
            except ValueError:
                pass
        if lots:
            try:
                last_dt = date.fromisoformat(str(lots[-1]["date"])[:10])
                if (today_dt - last_dt).days < 14:
                    continue
            except ValueError:
                pass

        reminders.append({
            "position_key": key,
            "scheme_code": code,
            "short_name": holding.get("short_name", code),
            "ym": curr_ym,
            "expected_date": sched_dt.isoformat(),
            "monthly_sip_inr": round(sip_amt, 2),
        })

    return out, reminders
