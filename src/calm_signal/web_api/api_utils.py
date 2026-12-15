"""Shared middleware helpers (DB bootstrap, CSRF, session auth, rate limiting) for api/*.py routes."""

from __future__ import annotations

import hmac
import os
from http.server import BaseHTTPRequestHandler
from typing import Any

import truststore

from calm_signal.web_api.db import NeonDB, check_rate_limit
from calm_signal.web_api.http import (
    get_client_ip,
    get_session_user,
    send_error_json,
    verify_same_origin,
)

truststore.inject_into_ssl()
_SCHEMA_READY = False


def get_db() -> NeonDB:
    """Return NeonDB/psycopg client and ensure schema once per cold instance."""
    global _SCHEMA_READY
    db = NeonDB()
    if not _SCHEMA_READY:
        db.ensure_schema()
        _SCHEMA_READY = True
    return db


def require_csrf(handler: BaseHTTPRequestHandler) -> bool:
    if not verify_same_origin(handler):
        send_error_json(handler, 403, "CSRF_BLOCKED", "Cross-origin state-changing request rejected.")
        return False
    return True


def require_session(handler: BaseHTTPRequestHandler, check_csrf: bool = False) -> dict[str, Any] | None:
    if check_csrf and not require_csrf(handler):
        return None
    user = get_session_user(handler)
    if not user or not user.get("uid"):
        send_error_json(handler, 401, "UNAUTHORIZED", "Authentication required.")
        return None
    return user


def enforce_rate_limit(
    handler: BaseHTTPRequestHandler,
    db: NeonDB,
    prefix: str,
    max_hits: int = 30,
    window_sec: int = 60,
) -> bool:
    ip = get_client_ip(handler)
    if not check_rate_limit(db, f"{prefix}:{ip}", max_hits=max_hits, window_sec=window_sec):
        send_error_json(handler, 429, "RATE_LIMITED", "Too many requests. Please wait a moment and try again.")
        return False
    return True


def verify_cron_auth(handler: BaseHTTPRequestHandler) -> bool:
    secret = os.environ.get("CRON_SECRET", "").strip()
    auth = (handler.headers.get("Authorization") or "").strip()
    if not secret or not hmac.compare_digest(auth, f"Bearer {secret}"):
        send_error_json(handler, 401, "CRON_UNAUTHORIZED", "Invalid or missing CRON_SECRET bearer token.")
        return False
    return True
