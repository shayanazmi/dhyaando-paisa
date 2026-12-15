"""AES-256-GCM token encryption, HMAC-SHA256 session cookies, and OAuth PKCE helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SESSION_COOKIE_NAME = "dp_session"
OAUTH_STATE_COOKIE_NAME = "dp_oauth_state"
DEFAULT_SESSION_TTL_SEC = 60 * 60 * 24 * 30  # 30 days ("Remember this device")


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(val: str) -> bytes:
    pad = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + pad)


def _derive_aes_key(secret: str | None = None) -> bytes:
    raw = secret or os.environ.get("TOKEN_ENCRYPTION_KEY", "")
    if not raw:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY environment variable is not configured")
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _get_session_secret(secret: str | None = None) -> bytes:
    raw = secret or os.environ.get("SESSION_SECRET", "")
    if not raw:
        raise RuntimeError("SESSION_SECRET environment variable is not configured")
    return raw.encode("utf-8")


def encrypt_secret(plaintext: str, key_secret: str | None = None, key_version: str = "v1") -> str:
    """Encrypt a sensitive token (e.g. OAuth refresh_token) with AES-256-GCM and version prefix."""
    key = _derive_aes_key(key_secret)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), key_version.encode("ascii"))
    return f"{key_version}:{_b64u_encode(nonce)}:{_b64u_encode(ct)}"


def decrypt_secret(ciphertext: str, key_secret: str | None = None) -> str:
    """Decrypt a versioned AES-256-GCM ciphertext (`v1:<nonce>:<ct>`)."""
    parts = ciphertext.split(":", 2)
    if len(parts) != 3:
        raise ValueError("Invalid encrypted secret format")
    key_version, nonce_b64, ct_b64 = parts
    key = _derive_aes_key(key_secret)
    pt = AESGCM(key).decrypt(_b64u_decode(nonce_b64), _b64u_decode(ct_b64), key_version.encode("ascii"))
    return pt.decode("utf-8")


def sign_token(payload: dict[str, Any], ttl_sec: int = DEFAULT_SESSION_TTL_SEC, secret: str | None = None) -> str:
    """Create a compact HMAC-SHA256 signed JSON token."""
    now = int(time.time())
    body = {**payload, "iat": now, "exp": now + ttl_sec}
    encoded = _b64u_encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(_get_session_secret(secret), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64u_encode(sig)}"


def verify_token(token: str, secret: str | None = None) -> dict[str, Any] | None:
    """Verify HMAC-SHA256 signature and expiration; return payload or None."""
    if not token or "." not in token:
        return None
    try:
        encoded, sig_b64 = token.split(".", 1)
        expected = hmac.new(_get_session_secret(secret), encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64u_decode(sig_b64), expected):
            return None
        payload = json.loads(_b64u_decode(encoded).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def generate_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge_s256) for OAuth2 PKCE."""
    verifier = _b64u_encode(secrets.token_bytes(32))
    challenge = _b64u_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def build_cookie_header(
    name: str,
    value: str,
    max_age: int = DEFAULT_SESSION_TTL_SEC,
    secure: bool = True,
) -> str:
    """Build an HttpOnly, SameSite=Lax Set-Cookie header value."""
    parts = [f"{name}={value}", "Path=/", f"Max-Age={max_age}", "HttpOnly", "SameSite=Lax"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)
