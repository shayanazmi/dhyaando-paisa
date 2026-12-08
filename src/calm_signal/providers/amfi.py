"""AMFI Direct-Growth NAV ingestion via api.mfapi.in and header-aware NAVAll.txt fallback."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests

logger = logging.getLogger(__name__)

MFAPI_BASE_URL = "https://api.mfapi.in/mf/{scheme_code}"
AMFI_NAVALL_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
REQUEST_TIMEOUT = (5, 15)  # 5s connect, 15s read


def validate_nav_series(df: pd.DataFrame, label: str) -> pd.Series:
    """Validate Date/NAV DataFrame and return monotonic DatetimeIndex pd.Series."""
    if df.empty or list(df.columns) != ["Date", "NAV"]:
        raise ValueError(f"{label}: invalid AMFI DataFrame columns={list(df.columns)}")
    dates = pd.to_datetime(df["Date"], format="%Y-%m-%d", errors="raise")
    navs = pd.to_numeric(df["NAV"], errors="raise")
    if dates.isna().any() or navs.isna().any():
        raise ValueError(f"{label}: NaN found in dates or NAVs")
    if (navs <= 0).any():
        raise ValueError(f"{label}: non-positive NAV value detected")
    if not dates.is_monotonic_increasing:
        raise ValueError(f"{label}: dates not monotonically increasing")
    if not dates.is_unique:
        raise ValueError(f"{label}: duplicate dates detected")
    series = pd.Series(navs.astype(float).values, index=pd.DatetimeIndex(dates), name=label)
    return series


def parse_mfapi_payload(payload: dict[str, Any], scheme_code: str) -> pd.Series:
    """Parse an api.mfapi.in JSON payload into a validated NAV Series."""
    if not isinstance(payload, dict) or payload.get("status") != "SUCCESS":
        raise ValueError(f"mfapi {scheme_code}: unexpected status={payload.get('status')!r}")
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        raise ValueError(f"mfapi {scheme_code}: empty or non-list 'data'")

    rows: list[tuple[datetime, float]] = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict) or "date" not in item or "nav" not in item:
            raise ValueError(f"mfapi {scheme_code}: malformed record at {idx}")
        dt = datetime.strptime(str(item["date"]).strip(), "%d-%m-%Y")
        nav = float(item["nav"])
        if nav <= 0:
            raise ValueError(f"mfapi {scheme_code}: non-positive nav {nav}")
        rows.append((dt, nav))

    df = pd.DataFrame(rows, columns=["Date", "NAV"]).sort_values("Date")
    dup_mask = df["Date"].duplicated(keep=False)
    if dup_mask.any():
        for dt_val, grp in df[dup_mask].groupby("Date"):
            if grp["NAV"].nunique() > 1:
                raise ValueError(f"mfapi {scheme_code}: conflicting duplicate NAV on {dt_val}")
        df = df.drop_duplicates(subset=["Date"], keep="first")

    df["Date"] = df["Date"].dt.strftime("%Y-%m-%d")
    df.reset_index(drop=True, inplace=True)
    return validate_nav_series(df, scheme_code)


def parse_navall_text(text: str, target_codes: set[str]) -> dict[str, tuple[pd.Timestamp, float]]:
    """Header-aware parser for official AMFI NAVAll.txt (; delimited)."""
    lines = text.splitlines()
    code_idx: int | None = None
    nav_idx: int | None = None
    date_idx: int | None = None

    for line in lines[:25]:
        if ";" not in line:
            continue
        cols = [c.strip().lower() for c in line.split(";")]
        if "scheme code" in cols and "net asset value" in cols and "date" in cols:
            code_idx = cols.index("scheme code")
            nav_idx = cols.index("net asset value")
            date_idx = cols.index("date")
            break

    if code_idx is None or nav_idx is None or date_idx is None:
        raise ValueError("NAVAll.txt header missing required columns (Scheme Code / Net Asset Value / Date)")

    min_len = max(code_idx, nav_idx, date_idx) + 1
    updates: dict[str, tuple[pd.Timestamp, float]] = {}
    for line in lines:
        if ";" not in line:
            continue
        parts = line.split(";")
        if len(parts) < min_len:
            continue
        code = parts[code_idx].strip()
        if code not in target_codes:
            continue
        nav_raw = parts[nav_idx].strip()
        dt_raw = parts[date_idx].strip()
        try:
            nav = float(nav_raw)
            dt = pd.Timestamp(datetime.strptime(dt_raw, "%d-%b-%Y").date())
        except ValueError:
            continue
        if nav > 0:
            updates[code] = (dt, nav)
    return updates


def _read_cached_series(csv_path: Path, scheme_code: str) -> pd.Series | None:
    if not csv_path.exists():
        return None
    try:
        df = pd.read_csv(csv_path)
        return validate_nav_series(df, scheme_code)
    except Exception:
        return None


def _write_cached_series(series: pd.Series, csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame({"Date": series.index.strftime("%Y-%m-%d"), "NAV": series.values.astype(float)})
    tmp = csv_path.with_name(f".{csv_path.name}.tmp")
    df.to_csv(tmp, index=False)
    tmp.replace(csv_path)


def fetch_all_amfi_schemes(
    scheme_codes: list[str],
    cache_dir: Path,
    session: requests.Session | None = None,
    use_navall_fallback: bool = True,
) -> tuple[dict[str, pd.Series], dict[str, Any]]:
    """Fetch full AMFI history for all requested schemes, preserving cache + NAVAll fallback on failure."""
    if session is None:
        sess = requests.Session()
        sess.headers.update({"User-Agent": "CalmSignalBot/1.0"})
    else:
        sess = session
    amfi_cache = cache_dir / "amfi"
    series_map: dict[str, pd.Series] = {}
    failed_codes: list[str] = []
    source_notes: dict[str, str] = {}
    fallback_used = False

    for code in scheme_codes:
        cache_csv = amfi_cache / f"{code}.csv"
        url = MFAPI_BASE_URL.format(scheme_code=code)
        last_err: Exception | None = None
        fetched: pd.Series | None = None

        for attempt in range(3):
            try:
                resp = sess.get(url, timeout=REQUEST_TIMEOUT)
                resp.raise_for_status()
                fetched = parse_mfapi_payload(resp.json(), code)
                _write_cached_series(fetched, cache_csv)
                source_notes[code] = "api.mfapi.in"
                break
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    time.sleep(0.5 * (2**attempt))

        if fetched is not None:
            series_map[code] = fetched
        else:
            cached = _read_cached_series(cache_csv, code)
            if cached is not None:
                series_map[code] = cached
                source_notes[code] = f"cache_fallback ({type(last_err).__name__})"
            failed_codes.append(code)
            logger.warning("AMFI mfapi fetch failed for %s: %s", code, last_err)

    if failed_codes and use_navall_fallback:
        try:
            resp = sess.get(AMFI_NAVALL_URL, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            updates = parse_navall_text(resp.text, set(failed_codes))
            for code, (dt, nav) in updates.items():
                fallback_used = True
                if code in series_map:
                    s = series_map[code].copy()
                    s.loc[dt] = nav
                    s = s.sort_index()
                    series_map[code] = s
                    _write_cached_series(s, amfi_cache / f"{code}.csv")
                else:
                    series_map[code] = pd.Series([nav], index=pd.DatetimeIndex([dt]), name=code)
                source_notes[code] = "amfi_navall_fallback"
        except Exception as exc:
            logger.warning("AMFI NAVAll.txt fallback failed: %s", exc)

    status = {
        "provider": "amfi",
        "status": "healthy" if not failed_codes else ("degraded" if len(series_map) == len(scheme_codes) else "failed"),
        "schemes_requested": len(scheme_codes),
        "schemes_loaded": len(series_map),
        "mfapi_failed_codes": failed_codes,
        "navall_fallback_used": fallback_used,
        "sources": source_notes,
    }
    return series_map, status
