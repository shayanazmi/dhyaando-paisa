"""End-to-end CLI runner for Calm Signal daily/weekly static JSON pipeline."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any

import truststore

from calm_signal.analytics.daily import build_daily_pulse, build_health_snapshot, build_history_series
from calm_signal.analytics.weekly import build_weekly_deepdive
from calm_signal.explainer.advisor import build_explanations
from calm_signal.ledger.sip_ledger import load_seed_ledger, sync_autonomous_sips
from calm_signal.providers.amfi import fetch_all_amfi_schemes
from calm_signal.providers.market import fetch_market_regime
from calm_signal.sentiment.rss_fetcher import fetch_balanced_news
from calm_signal.settings import CACHE_DIR, DATA_V1_DIR, ist_today_date, load_json_config
from calm_signal.validators.json_io import atomic_write_json, load_existing_json, measure_bundle_sizes

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def collect_scheme_codes(config: dict[str, Any], qual_meta: dict[str, Any], include_peers: bool) -> list[str]:
    """Collect unique AMFI Direct-Growth scheme codes (held + benchmarks + optional peers)."""
    codes: list[str] = []
    for f in config.get("funds", []):
        codes.append(str(f["scheme_code"]))
    for b in config.get("benchmarks", []):
        codes.append(str(b["scheme_code"]))
    if include_peers:
        for bucket in ("small_cap", "esg_ethical"):
            for item in qual_meta.get(bucket, {}).values():
                if item.get("code"):
                    codes.append(str(item["code"]))
    return list(dict.fromkeys(codes))


def run_pipeline(mode: str = "all", out_dir: Path | None = None, cache_dir: Path | None = None) -> dict[str, Any]:
    """Execute daily/weekly/all pipeline stages with atomic JSON writes and outage preservation."""
    truststore.inject_into_ssl()
    target_dir = out_dir or DATA_V1_DIR
    work_cache = cache_dir or CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    config = load_json_config("portfolio_config.json")
    qual_meta = load_json_config("qual_meta.json")
    feeds_cfg = load_json_config("feeds.json")

    include_peers = mode in ("weekly", "all")
    codes = collect_scheme_codes(config, qual_meta, include_peers=include_peers)
    amfi_series, amfi_status = fetch_all_amfi_schemes(codes, cache_dir=work_cache)
    yf_dfs, yf_status = fetch_market_regime(cache_dir=work_cache)

    held_codes = [str(f["scheme_code"]) for f in config.get("funds", [])]
    missing_held = [c for c in held_codes if c not in amfi_series or len(amfi_series[c]) < 2]

    existing_daily = load_existing_json(target_dir / "daily_pulse.json")
    existing_weekly = load_existing_json(target_dir / "weekly_deepdive.json")

    if missing_held:
        logger.error("AMFI series missing held schemes %s; preserving prior valid snapshots.", missing_held)
        daily_pulse = existing_daily
        weekly_deepdive = existing_weekly
    else:
        seed_ledger = load_seed_ledger()
        synced_ledger, due_reminders = sync_autonomous_sips(seed_ledger, amfi_series, as_of_date=ist_today_date())
        if due_reminders:
            logger.info("Found %d pending SIP reminder(s).", len(due_reminders))
        daily_pulse = build_daily_pulse(synced_ledger, amfi_series, yf_dfs, config, due_reminders=due_reminders)
        atomic_write_json(daily_pulse, target_dir / "daily_pulse.json", "daily_pulse.schema.json")

        history_series = build_history_series(daily_pulse, amfi_series, yf_dfs, years=5)
        atomic_write_json(history_series, target_dir / "history_series.json", "history_series.schema.json")

        if mode in ("weekly", "all"):
            weekly_deepdive = build_weekly_deepdive(daily_pulse, synced_ledger, amfi_series, qual_meta, config)
            atomic_write_json(weekly_deepdive, target_dir / "weekly_deepdive.json", "weekly_deepdive.schema.json")
        else:
            weekly_deepdive = existing_weekly

    news_payload, rss_status = fetch_balanced_news(feeds_cfg)
    if news_payload["items"] or not (target_dir / "news.json").exists():
        atomic_write_json(news_payload, target_dir / "news.json", "news.schema.json")
    else:
        news_payload = load_existing_json(target_dir / "news.json") or news_payload

    if daily_pulse is not None:
        exp_payload, llm_status = build_explanations(daily_pulse, weekly_deepdive, news_payload, mode=mode, config=config)
        atomic_write_json(exp_payload, target_dir / "explanations.json", "explanations.schema.json")
    else:
        llm_status = {"provider": "nvidia_nim", "status": "skipped", "reason": "no valid daily_pulse snapshot"}

    bundle_metrics = measure_bundle_sizes(target_dir)
    health_payload = build_health_snapshot(
        amfi_status=amfi_status,
        yf_status=yf_status,
        rss_status=rss_status,
        llm_status=llm_status,
        qual_meta=qual_meta,
        config=config,
        bundle_metrics=bundle_metrics,
    )
    atomic_write_json(health_payload, target_dir / "health.json", "health.schema.json")

    if missing_held and existing_daily is None:
        raise RuntimeError(f"AMFI bootstrap failed with no prior valid snapshot for {missing_held}")

    logger.info(
        "Pipeline (%s) finished. Initial gzipped bundle: %.2f KB (within budget: %s)",
        mode,
        bundle_metrics["initial_bundle_gzip_kb"],
        bundle_metrics["within_initial_budget"],
    )
    return health_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Calm Signal static JSON pipeline")
    parser.add_argument("--mode", choices=["daily", "weekly", "all"], default="all")
    args = parser.parse_args()
    run_pipeline(mode=args.mode)


if __name__ == "__main__":
    main()
