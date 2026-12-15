"""Shared HTTP request/response/session/CSRF helpers for Vercel Python Serverless handlers."""

from __future__ import annotations

import json
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs, urlparse

from calm_signal.web_api.crypto import SESSION_COOKIE_NAME, verify_token


def read_json_body(handler: BaseHTTPRequestHandler, max_bytes: int = 4_194_304) -> dict[str, Any]:
    """Read and parse JSON request body with size cap (default 4 MiB < Vercel 4.5 MB limit)."""
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    if length > max_bytes:
        raise ValueError(f"Request body exceeds {max_bytes} bytes limit")
    raw = handler.rfile.read(length)
    data = json.loads(raw.decode("utf-8"))
    return data if isinstance(data, dict) else {}


def get_query_params(handler: BaseHTTPRequestHandler) -> dict[str, str]:
    """Return single-value query params from request URL."""
    qs = parse_qs(urlparse(handler.path).query)
    return {k: v[0] for k, v in qs.items() if v}


def get_cookie(handler: BaseHTTPRequestHandler, name: str) -> str | None:
    """Extract a named cookie from Cookie header."""
    raw = handler.headers.get("Cookie") or ""
    if not raw:
        return None
    jar = SimpleCookie()
    jar.load(raw)
    morsel = jar.get(name)
    return morsel.value if morsel else None


def get_session_user(handler: BaseHTTPRequestHandler) -> dict[str, Any] | None:
    """Return verified session payload or None if unauthenticated."""
    tok = get_cookie(handler, SESSION_COOKIE_NAME)
    if not tok:
        return None
    return verify_token(tok)


def get_client_ip(handler: BaseHTTPRequestHandler) -> str:
    fwd = handler.headers.get("X-Forwarded-For") or ""
    if fwd:
        return fwd.split(",")[0].strip()
    return handler.client_address[0] if handler.client_address else "unknown"


def verify_same_origin(handler: BaseHTTPRequestHandler) -> bool:
    """Enforce Origin/Referer same-host check on state-changing requests to block CSRF."""
    host = (handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or "").split(",")[0].strip().lower()
    if not host:
        return True
    origin = (handler.headers.get("Origin") or "").strip()
    if origin:
        parsed = urlparse(origin)
        return parsed.netloc.lower() == host
    referer = (handler.headers.get("Referer") or "").strip()
    if referer:
        parsed = urlparse(referer)
        return parsed.netloc.lower() == host
    return False


def is_https_request(handler: BaseHTTPRequestHandler) -> bool:
    proto = (handler.headers.get("X-Forwarded-Proto") or "").lower()
    if proto:
        return proto == "https"
    host = (handler.headers.get("Host") or "").lower()
    return not (host.startswith("localhost") or host.startswith("127.0.0.1"))


def send_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    payload: Any,
    extra_headers: list[tuple[str, str]] | None = None,
) -> None:
    """Write JSON response with proper headers."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    for k, v in extra_headers or []:
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


def send_error_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    error_code: str,
    message: str,
    extra_headers: list[tuple[str, str]] | None = None,
) -> None:
    """Write uniform JSON error payload."""
    send_json(handler, status, {"error": message, "error_code": error_code}, extra_headers=extra_headers)


def send_redirect(
    handler: BaseHTTPRequestHandler,
    location: str,
    extra_headers: list[tuple[str, str]] | None = None,
) -> None:
    """Send 302 redirect response."""
    handler.send_response(302)
    handler.send_header("Location", location)
    for k, v in extra_headers or []:
        handler.send_header(k, v)
    handler.end_headers()
