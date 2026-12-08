"""Strict RFC-8259 atomic JSON serialization, schema validation, and bundle budgeting."""

from __future__ import annotations

import gzip
import json
import math
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from calm_signal.settings import SCHEMAS_DIR


def sanitize_json(obj: Any) -> Any:
    """Recursively replace non-finite floats (NaN/Inf) and numpy scalars with strict JSON types."""
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if hasattr(obj, "item") and callable(obj.item):
        return sanitize_json(obj.item())
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json(v) for v in obj]
    return str(obj)


def validate_against_schema(payload: dict[str, Any], schema_filename: str) -> None:
    """Validate payload against a Draft 2020-12 schema in schemas/."""
    schema_path = SCHEMAS_DIR / schema_filename
    with open(schema_path, "r", encoding="utf-8") as fh:
        schema = json.load(fh)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
    if errors:
        first = errors[0]
        loc = ".".join(str(p) for p in first.path) or "<root>"
        raise ValueError(f"Schema validation failed for {schema_filename} at {loc}: {first.message}")


def atomic_write_json(
    payload: dict[str, Any],
    target_path: Path,
    schema_filename: str | None = None,
) -> dict[str, Any]:
    """Sanitize, optionally schema-validate, and atomically write strict RFC-8259 JSON."""
    clean = sanitize_json(payload)
    if schema_filename is not None:
        validate_against_schema(clean, schema_filename)

    raw_text = json.dumps(clean, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.name}.tmp.{os.getpid()}")
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(raw_text)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return clean


def load_existing_json(path: Path) -> dict[str, Any] | None:
    """Return existing parsed JSON artifact if valid, else None."""
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def measure_bundle_sizes(data_dir: Path) -> dict[str, Any]:
    """Compute raw and gzipped sizes of v1 initial bundle and lazy history artifact."""
    initial_files = [
        "daily_pulse.json",
        "weekly_deepdive.json",
        "news.json",
        "explanations.json",
        "health.json",
    ]
    initial_raw = 0
    initial_gz = 0
    per_file: dict[str, dict[str, int]] = {}

    for fname in [*initial_files, "history_series.json"]:
        fp = data_dir / fname
        if not fp.exists():
            continue
        blob = fp.read_bytes()
        gz_len = len(gzip.compress(blob, compresslevel=6))
        per_file[fname] = {"raw_bytes": len(blob), "gzip_bytes": gz_len}
        if fname in initial_files:
            initial_raw += len(blob)
            initial_gz += gz_len

    return {
        "initial_bundle_raw_kb": round(initial_raw / 1024.0, 2),
        "initial_bundle_gzip_kb": round(initial_gz / 1024.0, 2),
        "initial_budget_gzip_kb": 250.0,
        "within_initial_budget": (initial_gz / 1024.0) <= 250.0,
        "history_raw_kb": round(per_file.get("history_series.json", {}).get("raw_bytes", 0) / 1024.0, 2),
        "history_budget_raw_kb": 1536.0,
        "within_history_budget": (per_file.get("history_series.json", {}).get("raw_bytes", 0) / 1024.0) <= 1536.0,
        "files": per_file,
    }
