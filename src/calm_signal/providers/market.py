"""Yahoo Finance market regime fetcher (^INDIAVIX, ^NSEI) with graceful 429 degradation."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

CORE_TICKERS = ("^NSEI", "^INDIAVIX")


def _extract_ticker_df(raw: pd.DataFrame) -> pd.DataFrame:
    if raw is None or raw.empty:
        raise ValueError("Empty DataFrame returned by yfinance")
    df = raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.reset_index()
    if "Date" not in df.columns and "Datetime" in df.columns:
        df = df.rename(columns={"Datetime": "Date"})
    df["Date"] = pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d")
    keep = ["Date", "Open", "High", "Low", "Close", "Volume"]
    for col in keep:
        if col not in df.columns:
            df[col] = pd.NA
    out = df[keep].dropna(subset=["Close"]).sort_values("Date").drop_duplicates(subset=["Date"], keep="last")
    if out.empty:
        raise ValueError("No valid Close prices returned")
    return out.reset_index(drop=True)


def fetch_market_regime(
    cache_dir: Path,
    lookback_years: int = 6,
) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    """Fetch ^NSEI and ^INDIAVIX from Yahoo Finance, degrading cleanly to cached CSVs on error/429."""
    yf_cache = cache_dir / "yfinance"
    yf_cache.mkdir(parents=True, exist_ok=True)
    end_dt = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    start_dt = (datetime.now() - timedelta(days=365 * lookback_years)).strftime("%Y-%m-%d")

    dfs: dict[str, pd.DataFrame] = {}
    failed: dict[str, str] = {}

    for ticker in CORE_TICKERS:
        safe_name = ticker.replace("^", "").lower() + ".csv"
        cache_path = yf_cache / safe_name
        try:
            raw = yf.download(
                ticker,
                start=start_dt,
                end=end_dt,
                auto_adjust=False,
                progress=False,
                threads=False,
            )
            clean_df = _extract_ticker_df(raw)
            tmp = cache_path.with_name(f".{cache_path.name}.tmp")
            clean_df.to_csv(tmp, index=False)
            tmp.replace(cache_path)
            dfs[ticker] = clean_df
        except Exception as exc:
            logger.warning("Yahoo Finance fetch failed for %s: %s", ticker, exc)
            failed[ticker] = str(exc)
            if cache_path.exists():
                try:
                    dfs[ticker] = pd.read_csv(cache_path)
                except Exception:
                    pass

    status = {
        "provider": "yfinance",
        "status": "healthy" if not failed else ("degraded" if dfs else "failed"),
        "tickers_loaded": sorted(dfs.keys()),
        "failures": failed,
    }
    return dfs, status
