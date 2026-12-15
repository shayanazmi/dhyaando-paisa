"""Dual-transport Postgres client (Neon HTTP SQL API + psycopg v3 for PgBouncer/Supabase)."""

from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.parse import urlparse

import requests

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
      id TEXT PRIMARY KEY,
      email TEXT UNIQUE NOT NULL,
      display_name TEXT,
      google_sub TEXT UNIQUE,
      recovery_hash TEXT,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS recovery_hash TEXT",
    """
    CREATE TABLE IF NOT EXISTS user_credentials (
      id TEXT PRIMARY KEY,
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      credential_id TEXT UNIQUE NOT NULL,
      public_key TEXT NOT NULL,
      sign_count BIGINT NOT NULL DEFAULT 0,
      device_name TEXT,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS auth_challenges (
      id TEXT PRIMARY KEY,
      user_id TEXT,
      purpose TEXT NOT NULL,
      challenge TEXT NOT NULL,
      payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
      expires_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_connections (
      id TEXT PRIMARY KEY,
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      provider TEXT NOT NULL,
      account_email TEXT,
      encrypted_refresh_token TEXT,
      scopes TEXT,
      status TEXT NOT NULL DEFAULT 'active',
      last_synced_at TIMESTAMPTZ,
      UNIQUE (user_id, provider, account_email)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_portfolios (
      user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      config_json JSONB NOT NULL,
      ledger_seed_json JSONB NOT NULL,
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_jobs (
      job_id TEXT PRIMARY KEY,
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      status TEXT NOT NULL,
      stage TEXT NOT NULL,
      error_code TEXT,
      error_detail TEXT,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      finished_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_snapshots (
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      kind TEXT NOT NULL,
      payload_json JSONB NOT NULL,
      computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      PRIMARY KEY (user_id, kind)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shared_cache (
      cache_key TEXT PRIMARY KEY,
      payload_json JSONB NOT NULL,
      expires_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rate_limits (
      bucket_key TEXT PRIMARY KEY,
      hits INT NOT NULL DEFAULT 0,
      window_start TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
]

_TOKEN_OR_PARAM_RE = re.compile(r"'(?:''|[^'])*'|\$(\d+)")


def bind_dollar_params_to_psycopg(sql: str, params: list[Any] | None = None) -> tuple[str, tuple[Any, ...]]:
    """Convert Postgres `$1, $2` placeholders outside single-quoted literals to psycopg `%s`."""
    source_params = list(params or [])
    reordered: list[Any] = []

    def _replace(match: re.Match[str]) -> str:
        idx_str = match.group(1)
        if idx_str is None:
            return match.group(0)
        pos = int(idx_str) - 1
        if pos < 0 or pos >= len(source_params):
            raise ValueError(f"Missing SQL parameter for ${idx_str}")
        reordered.append(source_params[pos])
        return "%s"

    converted_sql = _TOKEN_OR_PARAM_RE.sub(_replace, sql)
    return converted_sql, tuple(reordered)


class NeonDB:
    """Dual-driver serverless Postgres client (Neon HTTP SQL API or psycopg v3 PgBouncer-safe)."""

    def __init__(self, database_url: str | None = None, http_url: str | None = None) -> None:
        self.database_url = (database_url or os.environ.get("DATABASE_URL", "")).strip()
        if not self.database_url:
            raise RuntimeError("DATABASE_URL environment variable is not configured")

        parsed = urlparse(self.database_url)
        host = (parsed.hostname or "").lower()
        explicit_http = (http_url or os.environ.get("NEON_HTTP_URL", "")).strip()
        if explicit_http:
            self.transport = "neon_http"
            self.http_url = explicit_http
        elif "neon.tech" in host and not os.environ.get("FORCE_PSYCOPG"):
            self.transport = "neon_http"
            self.http_url = f"https://{parsed.hostname}/sql"
        else:
            self.transport = "psycopg"
            self.http_url = ""

    def query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        """Execute a parameterized SQL statement against Neon HTTP or Postgres via psycopg."""
        if self.transport == "neon_http":
            resp = requests.post(
                self.http_url,
                headers={
                    "Neon-Connection-String": self.database_url,
                    "Content-Type": "application/json",
                },
                json={"query": sql, "params": params or []},
                timeout=(5, 20),
            )
            resp.raise_for_status()
            data = resp.json()
            return list(data.get("rows") or [])

        import psycopg
        from psycopg.rows import dict_row

        pg_sql, pg_params = bind_dollar_params_to_psycopg(sql, params)
        with psycopg.connect(
            self.database_url,
            prepare_threshold=None,
            autocommit=True,
            connect_timeout=10,
            row_factory=dict_row,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(pg_sql, pg_params)
                if cur.description is None:
                    return []
                return [dict(row) for row in cur.fetchall()]

    def ensure_schema(self) -> None:
        """Create all multi-tenant tables idempotently."""
        for stmt in SCHEMA_STATEMENTS:
            self.query(stmt.strip())


def check_rate_limit(db: NeonDB, bucket_key: str, max_hits: int = 30, window_sec: int = 60) -> bool:
    """Return True if request is allowed under the fixed window, False if rate-limited."""
    rows = db.query(
        """
        INSERT INTO rate_limits (bucket_key, hits, window_start)
        VALUES ($1, 1, NOW())
        ON CONFLICT (bucket_key) DO UPDATE SET
          hits = CASE
            WHEN rate_limits.window_start < NOW() - ($2 || ' seconds')::INTERVAL THEN 1
            ELSE rate_limits.hits + 1
          END,
          window_start = CASE
            WHEN rate_limits.window_start < NOW() - ($2 || ' seconds')::INTERVAL THEN NOW()
            ELSE rate_limits.window_start
          END
        RETURNING hits
        """,
        [bucket_key, str(window_sec)],
    )
    hits = int(rows[0]["hits"]) if rows else 1
    return hits <= max_hits


def get_cached_json(db: NeonDB, cache_key: str) -> Any | None:
    """Return cached JSON payload from `shared_cache` if unexpired, else None."""
    rows = db.query(
        "SELECT payload_json FROM shared_cache WHERE cache_key = $1 AND expires_at > NOW()",
        [cache_key],
    )
    if not rows:
        return None
    val = rows[0].get("payload_json")
    if isinstance(val, str):
        return json.loads(val)
    return val


def set_cached_json(db: NeonDB, cache_key: str, payload: Any, ttl_sec: int) -> None:
    """Upsert JSON payload into `shared_cache` with a TTL in seconds."""
    db.query(
        """
        INSERT INTO shared_cache (cache_key, payload_json, expires_at)
        VALUES ($1, $2::jsonb, NOW() + ($3 || ' seconds')::INTERVAL)
        ON CONFLICT (cache_key) DO UPDATE SET
          payload_json = $2::jsonb,
          expires_at = NOW() + ($3 || ' seconds')::INTERVAL
        """,
        [cache_key, serialize_jsonb(payload), str(max(60, int(ttl_sec)))],
    )


def serialize_jsonb(obj: Any) -> str:
    """Serialize Python object to compact JSON string for JSONB parameters."""
    return json.dumps(obj, separators=(",", ":"))
