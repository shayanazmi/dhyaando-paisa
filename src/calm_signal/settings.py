"""Central configuration paths and loaders for Calm Signal."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
SCHEMAS_DIR = REPO_ROOT / "schemas"
DATA_V1_DIR = REPO_ROOT / "data" / "v1"
CACHE_DIR = REPO_ROOT / "data" / "cache"
WEB_DIR = REPO_ROOT / "web"

IST = timezone(timedelta(hours=5, minutes=30))
STAMP_DUTY_RATE = 0.00005
DAY_COUNT = 365.25


def utc_now_iso() -> str:
    """Return ISO-8601 UTC timestamp with Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ist_today_date() -> datetime.date:
    """Return current calendar date in IST."""
    return datetime.now(IST).date()


def load_json_config(filename: str) -> dict[str, Any]:
    """Load a JSON configuration file from config/."""
    path = CONFIG_DIR / filename
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
