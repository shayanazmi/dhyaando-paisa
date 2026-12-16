"""Per-user multi-tenant portfolio sync runner with Postgres shared_cache & idempotent job locking."""

from __future__ import annotations

import logging
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from calm_signal.web_api.crypto import decrypt_secret
from calm_signal.web_api.db import NeonDB, get_cached_json, serialize_jsonb, set_cached_json

logger = logging.getLogger(__name__)

AMFI_CACHE_TTL_SEC = 4 * 3600
YF_CACHE_TTL_SEC = 3600
NEWS_CACHE_TTL_SEC = 2 * 3600
STALE_JOB_SEC = 180


def _update_job(
    db: NeonDB,
    job_id: str,
    status: str,
    stage: str,
    error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    db.query(
        """
        UPDATE sync_jobs
        SET status = $2,
            stage = $3,
            error_code = $4,
            error_detail = $5,
            finished_at = CASE WHEN $2 IN ('completed', 'failed') THEN NOW() ELSE finished_at END
        WHERE job_id = $1
        """,
        [job_id, status, stage, error_code, error_detail],
    )


def acquire_sync_job(db: NeonDB, user_id: str) -> tuple[str, bool]:
    """Idempotently acquire a sync job lock; returns `(job_id, should_execute)`."""
    db.query(
        """
        UPDATE sync_jobs
        SET status = 'failed',
            stage = 'timeout',
            error_code = 'SYNC_TIMEOUT',
            error_detail = 'Previous sync exceeded 180s and was expired.',
            finished_at = NOW()
        WHERE user_id = $1
          AND status = 'running'
          AND created_at < NOW() - ($2 || ' seconds')::INTERVAL
        """,
        [user_id, str(STALE_JOB_SEC)],
    )
    active = db.query(
        """
        SELECT job_id FROM sync_jobs
        WHERE user_id = $1 AND status = 'running'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        [user_id],
    )
    if active:
        return str(active[0]["job_id"]), False

    job_id = f"job_{uuid.uuid4().hex[:16]}"
    db.query(
        "INSERT INTO sync_jobs (job_id, user_id, status, stage) VALUES ($1, $2, 'running', 'queued')",
        [job_id, user_id],
    )
    return job_id, True


def _load_amfi_with_shared_cache(
    db: NeonDB,
    codes: list[str],
    cache_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    import pandas as pd

    from calm_signal.providers.amfi import fetch_all_amfi_schemes

    series_map: dict[str, pd.Series] = {}
    missing_codes: list[str] = []
    sources: dict[str, str] = {}

    for code in codes:
        cached = get_cached_json(db, f"amfi:scheme:{code}")
        if isinstance(cached, list) and len(cached) >= 2:
            try:
                dates = pd.to_datetime([row[0] for row in cached])
                vals = [float(row[1]) for row in cached]
                series_map[code] = pd.Series(vals, index=pd.DatetimeIndex(dates), name=code)
                sources[code] = "shared_cache"
                continue
            except Exception:
                pass
        missing_codes.append(code)

    amfi_status: dict[str, Any] = {
        "provider": "amfi",
        "status": "healthy",
        "schemes_requested": len(codes),
        "schemes_loaded": len(series_map),
        "mfapi_failed_codes": [],
        "navall_fallback_used": False,
        "sources": sources,
    }

    if missing_codes:
        fetched_map, fetched_status = fetch_all_amfi_schemes(missing_codes, cache_dir=cache_dir)
        for code, s in fetched_map.items():
            series_map[code] = s
            if len(s) >= 2:
                rows = [[dt.strftime("%Y-%m-%d"), round(float(v), 4)] for dt, v in zip(s.index, s.values)]
                set_cached_json(db, f"amfi:scheme:{code}", rows, AMFI_CACHE_TTL_SEC)
        sources.update(fetched_status.get("sources", {}))
        amfi_status = {
            "provider": "amfi",
            "status": fetched_status.get("status", "healthy"),
            "schemes_requested": len(codes),
            "schemes_loaded": len(series_map),
            "mfapi_failed_codes": fetched_status.get("mfapi_failed_codes", []),
            "navall_fallback_used": fetched_status.get("navall_fallback_used", False),
            "sources": sources,
        }
    return series_map, amfi_status


def _load_market_with_shared_cache(db: NeonDB, cache_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    import pandas as pd

    from calm_signal.providers.market import fetch_market_regime

    cached = get_cached_json(db, "market:yf_regime")
    if isinstance(cached, dict) and isinstance(cached.get("frames"), dict):
        dfs = {k: pd.DataFrame(rows) for k, rows in cached["frames"].items() if rows}
        return dfs, cached.get("status", {"provider": "yfinance", "status": "healthy", "source": "shared_cache"})

    yf_dfs, yf_status = fetch_market_regime(cache_dir=cache_dir)
    if yf_dfs:
        frames = {
            k: df.assign(Date=df["Date"].astype(str)).to_dict(orient="records")
            for k, df in yf_dfs.items()
            if df is not None and not df.empty
        }
        set_cached_json(db, "market:yf_regime", {"frames": frames, "status": yf_status}, YF_CACHE_TTL_SEC)
    return yf_dfs, yf_status


def _load_news_with_shared_cache(db: NeonDB, feeds_cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    from calm_signal.sentiment.rss_fetcher import fetch_balanced_news

    cached = get_cached_json(db, "rss:news_v1")
    if isinstance(cached, dict) and isinstance(cached.get("payload"), dict):
        return cached["payload"], cached.get("status", {"provider": "rss", "status": "healthy"})

    news_payload, rss_status = fetch_balanced_news(feeds_cfg)
    if news_payload.get("items"):
        set_cached_json(db, "rss:news_v1", {"payload": news_payload, "status": rss_status}, NEWS_CACHE_TTL_SEC)
    return news_payload, rss_status


def run_user_sync(db: NeonDB, user_id: str, job_id: str, mode: str = "weekly") -> dict[str, Any]:
    """Execute staged sync for one user: Gmail (optional) -> shared_cache AMFI -> Quant -> Snapshots."""
    import truststore

    from calm_signal.analytics.daily import build_daily_pulse, build_health_snapshot, build_history_series
    from calm_signal.analytics.weekly import build_weekly_deepdive
    from calm_signal.explainer.advisor import build_explanations
    from calm_signal.ledger.sip_ledger import sync_autonomous_sips
    from calm_signal.providers.gmail_sync import fetch_gmail_allotment_events, merge_events_into_ledger
    from calm_signal.settings import ist_today_date, load_json_config

    truststore.inject_into_ssl()

    try:
        port_rows = db.query("SELECT config_json, ledger_seed_json FROM user_portfolios WHERE user_id = $1", [user_id])
        if not port_rows:
            _update_job(db, job_id, "failed", "missing_portfolio", "NO_PORTFOLIO", "No portfolio configured yet.")
            return {"status": "failed", "error_code": "NO_PORTFOLIO"}

        config = port_rows[0]["config_json"]
        ledger_seed = port_rows[0]["ledger_seed_json"]

        # Stage 1: Optional Gmail sync
        _update_job(db, job_id, "running", "gmail_sync")
        conn_rows = db.query(
            "SELECT id, encrypted_refresh_token FROM user_connections WHERE user_id = $1 AND provider = 'google_gmail' AND status = 'active'",
            [user_id],
        )
        if conn_rows and conn_rows[0].get("encrypted_refresh_token"):
            try:
                refresh_tok = decrypt_secret(conn_rows[0]["encrypted_refresh_token"])
                events = fetch_gmail_allotment_events(refresh_tok, config, days=60)
                if events:
                    ledger_seed, added, upgraded = merge_events_into_ledger(ledger_seed, events, provenance="gmail_verified")
                    if added or upgraded:
                        db.query(
                            "UPDATE user_portfolios SET ledger_seed_json = $2::jsonb, updated_at = NOW() WHERE user_id = $1",
                            [user_id, serialize_jsonb(ledger_seed)],
                        )
                db.query("UPDATE user_connections SET last_synced_at = NOW() WHERE id = $1", [conn_rows[0]["id"]])
            except Exception as exc:
                logger.warning("Gmail sync degraded for user %s: %s", user_id, exc)
                db.query("UPDATE user_connections SET status = 'expired' WHERE id = $1", [conn_rows[0]["id"]])

        # Stage 2: AMFI & Market Data (shared_cache backed)
        _update_job(db, job_id, "running", "fetching_amfi")
        codes = [str(f["scheme_code"]) for f in config.get("funds", []) if f.get("scheme_code")]
        for bench_code in ("120716", "147666", "147622", "147623"):
            if bench_code not in codes:
                codes.append(bench_code)

        with tempfile.TemporaryDirectory() as tmp_dir:
            cache_dir = Path(tmp_dir)
            amfi_series, amfi_status = _load_amfi_with_shared_cache(db, codes, cache_dir=cache_dir)
            yf_dfs, yf_status = _load_market_with_shared_cache(db, cache_dir=cache_dir)

        held_codes = [str(f["scheme_code"]) for f in config.get("funds", []) if f.get("scheme_code")]
        missing_held = [c for c in held_codes if c not in amfi_series or len(amfi_series[c]) < 2]
        if missing_held:
            _update_job(db, job_id, "failed", "fetching_amfi", "AMFI_INCOMPLETE", f"Missing >=2 NAVs for {missing_held}")
            return {"status": "failed", "error_code": "AMFI_INCOMPLETE"}

        # Stage 3: Compute Daily, History, Weekly, News, Explanations
        _update_job(db, job_id, "running", "computing_quant")
        synced_ledger, due_reminders = sync_autonomous_sips(ledger_seed, amfi_series, as_of_date=ist_today_date())
        daily_pulse = build_daily_pulse(synced_ledger, amfi_series, yf_dfs, config, due_reminders=due_reminders)
        history_series = build_history_series(daily_pulse, amfi_series, yf_dfs, years=5)

        qual_meta = load_json_config("qual_meta.json")
        feeds_cfg = load_json_config("feeds.json")
        weekly_deepdive = build_weekly_deepdive(daily_pulse, synced_ledger, amfi_series, qual_meta, config)
        news_payload, rss_status = _load_news_with_shared_cache(db, feeds_cfg)

        _update_job(db, job_id, "running", "generating_insights")
        explanations, llm_status = build_explanations(daily_pulse, weekly_deepdive, news_payload, mode=mode, config=config)
        health = build_health_snapshot(
            amfi_status=amfi_status,
            yf_status=yf_status,
            rss_status=rss_status,
            llm_status=llm_status,
            qual_meta=qual_meta,
            config=config,
            bundle_metrics={"initial_bundle_gzip_kb": 0.0, "within_initial_budget": True},
        )

        # Stage 4: Persist per-user snapshots
        _update_job(db, job_id, "running", "saving_snapshots")
        snapshots = {
            "daily_pulse": daily_pulse,
            "history_series": history_series,
            "weekly_deepdive": weekly_deepdive,
            "news": news_payload,
            "explanations": explanations,
            "health": health,
        }
        for kind, payload in snapshots.items():
            db.query(
                """
                INSERT INTO user_snapshots (user_id, kind, payload_json, computed_at)
                VALUES ($1, $2, $3::jsonb, NOW())
                ON CONFLICT (user_id, kind) DO UPDATE SET payload_json = $3::jsonb, computed_at = NOW()
                """,
                [user_id, kind, serialize_jsonb(payload)],
            )

        _update_job(db, job_id, "completed", "done")
        return {"status": "completed", "job_id": job_id}
    except Exception as exc:
        logger.exception("Sync failed for user %s job %s", user_id, job_id)
        try:
            _update_job(db, job_id, "failed", "error", "SYNC_FAILED", str(exc)[:300])
        except Exception:
            pass
        return {"status": "failed", "error_code": "SYNC_FAILED"}


def run_scheduled_fanout(db: NeonDB, mode: str = "daily", time_budget_sec: float = 240.0) -> dict[str, Any]:
    """Refresh active user portfolios ordered by staleness within a Fluid Compute time budget."""
    start = time.monotonic()
    rows = db.query(
        """
        SELECT p.user_id, MAX(s.computed_at) AS last_run
        FROM user_portfolios p
        LEFT JOIN user_snapshots s ON s.user_id = p.user_id
        GROUP BY p.user_id
        ORDER BY last_run ASC NULLS FIRST
        """
    )
    processed = 0
    failed = 0
    skipped_budget = 0
    for row in rows:
        if time.monotonic() - start > time_budget_sec:
            skipped_budget += 1
            continue
        uid = row["user_id"]
        job_id, should_exec = acquire_sync_job(db, uid)
        if not should_exec:
            continue
        res = run_user_sync(db, uid, job_id, mode=mode)
        if res.get("status") == "completed":
            processed += 1
        else:
            failed += 1
    return {
        "ok": True,
        "mode": mode,
        "processed": processed,
        "failed": failed,
        "skipped_budget": skipped_budget,
        "elapsed_sec": round(time.monotonic() - start, 2),
    }
