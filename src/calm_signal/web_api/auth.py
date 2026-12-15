"""Multi-tenant authentication: WebAuthn Passkeys, 128-bit Recovery Codes, and optional Google OAuth."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import uuid
from typing import Any
from urllib.parse import urlencode

import requests

from calm_signal.web_api.crypto import (
    DEFAULT_SESSION_TTL_SEC,
    OAUTH_STATE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    build_cookie_header,
    encrypt_secret,
    generate_pkce_pair,
    sign_token,
    verify_token,
)
from calm_signal.web_api.db import NeonDB, serialize_jsonb

RP_NAME = "DhyaanDo Paisa"
CHALLENGE_TTL_SEC = 300
PBKDF2_ITERATIONS = 200_000

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(val: str) -> bytes:
    pad = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + pad)


def get_auth_providers() -> dict[str, bool]:
    """Report which authentication & connector flows are configured in this deployment."""
    google_ready = bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"))
    return {
        "passkey": True,
        "recovery_code": True,
        "google": google_ready,
        "gmail": google_ready,
    }


def get_rp_context(host_header: str | None = None, proto_header: str | None = None) -> tuple[str, str]:
    """Resolve canonical WebAuthn `(rp_id, origin)` safely for Vercel prod, previews, or localhost."""
    explicit_rp = os.environ.get("WEBAUTHN_RP_ID", "").strip()
    explicit_origin = os.environ.get("WEBAUTHN_ORIGIN", "").strip()
    if explicit_rp and explicit_origin:
        return explicit_rp, explicit_origin

    raw_host = (host_header or "").split(",")[0].strip()
    if not raw_host:
        prod_host = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
        raw_host = prod_host or os.environ.get("VERCEL_URL", "").strip() or "localhost:3000"

    hostname = raw_host.split(":")[0].lower()
    scheme = (proto_header or ("http" if hostname in ("localhost", "127.0.0.1") else "https")).lower()
    origin = f"{scheme}://{raw_host}"
    return explicit_rp or hostname, explicit_origin or origin


def generate_recovery_code() -> str:
    """Generate a high-entropy 128-bit recovery code formatted in 4-char readable groups."""
    raw = base64.b32encode(secrets.token_bytes(16)).decode("ascii").rstrip("=")
    return "-".join(raw[i : i + 4] for i in range(0, min(len(raw), 24), 4))


def hash_recovery_code(code: str) -> str:
    """Hash a normalized recovery code with a random 16-byte salt using PBKDF2-HMAC-SHA256."""
    norm = re_normalize_code(code)
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", norm.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64u_encode(salt)}${_b64u_encode(dk)}"


def verify_recovery_code(code: str, stored_hash: str) -> bool:
    """Constant-time verify a recovery code against its salted PBKDF2 hash."""
    if not stored_hash or not code:
        return False
    try:
        alg, iter_s, salt_b64, dk_b64 = stored_hash.split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        iters = int(iter_s)
        salt = _b64u_decode(salt_b64)
        expected = _b64u_decode(dk_b64)
        actual = hashlib.pbkdf2_hmac("sha256", re_normalize_code(code).encode("utf-8"), salt, iters)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def re_normalize_code(code: str) -> str:
    return "".join(ch for ch in str(code).upper() if ch.isalnum())


def issue_session_cookie(user_row: dict[str, Any], secure: bool = True) -> str:
    """Issue signed HttpOnly session cookie for an authenticated user."""
    token = sign_token(
        {
            "uid": user_row["id"],
            "email": user_row["email"],
            "name": user_row.get("display_name") or user_row["email"].split("@")[0],
        },
        ttl_sec=DEFAULT_SESSION_TTL_SEC,
    )
    return build_cookie_header(SESSION_COOKIE_NAME, token, max_age=DEFAULT_SESSION_TTL_SEC, secure=secure)


def clear_session_cookie(secure: bool = True) -> str:
    return build_cookie_header(SESSION_COOKIE_NAME, "", max_age=0, secure=secure)


def _store_challenge(
    db: NeonDB,
    challenge: bytes,
    purpose: str,
    user_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> str:
    cid = f"ch_{uuid.uuid4().hex}"
    db.query(
        """
        INSERT INTO auth_challenges (id, user_id, purpose, challenge, payload_json, expires_at)
        VALUES ($1, $2, $3, $4, $5::jsonb, NOW() + ($6 || ' seconds')::INTERVAL)
        """,
        [cid, user_id, purpose, _b64u_encode(challenge), serialize_jsonb(payload or {}), str(CHALLENGE_TTL_SEC)],
    )
    return cid


def _consume_challenge(db: NeonDB, challenge_id: str, purpose: str) -> dict[str, Any] | None:
    rows = db.query(
        """
        DELETE FROM auth_challenges
        WHERE id = $1 AND purpose = $2 AND expires_at > NOW()
        RETURNING id, user_id, challenge, payload_json
        """,
        [challenge_id, purpose],
    )
    if not rows:
        return None
    row = rows[0]
    payload = row.get("payload_json")
    if isinstance(payload, str):
        payload = json.loads(payload)
    row["payload_json"] = payload or {}
    row["challenge_bytes"] = _b64u_decode(row["challenge"])
    return row


def begin_passkey_registration(
    db: NeonDB,
    email: str,
    display_name: str,
    rp_id: str,
    existing_user_id: str | None = None,
) -> dict[str, Any]:
    """Generate WebAuthn registration options and persist a single-use server challenge."""
    from webauthn import generate_registration_options
    from webauthn.helpers import options_to_json
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )

    clean_email = email.strip().lower()
    if "@" not in clean_email or len(clean_email) < 5:
        raise ValueError("Please enter a valid email address.")

    existing = db.query("SELECT id, display_name FROM users WHERE email = $1", [clean_email])
    if existing and existing_user_id is None:
        # Only allow registering a new passkey on an existing email if authenticated as that user
        raise ValueError("An account with this email already exists. Please sign in with your Passkey or Recovery Code.")

    user_id = existing_user_id or f"usr_{uuid.uuid4().hex[:16]}"
    exclude_creds: list[PublicKeyCredentialDescriptor] = []
    if existing_user_id:
        cred_rows = db.query("SELECT credential_id FROM user_credentials WHERE user_id = $1", [existing_user_id])
        exclude_creds = [
            PublicKeyCredentialDescriptor(id=_b64u_decode(r["credential_id"])) for r in cred_rows
        ]

    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_id=user_id.encode("utf-8"),
        user_name=clean_email,
        user_display_name=display_name.strip() or clean_email.split("@")[0],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        exclude_credentials=exclude_creds or None,
    )
    challenge_id = _store_challenge(
        db,
        options.challenge,
        purpose="register",
        user_id=user_id,
        payload={
            "email": clean_email,
            "display_name": display_name.strip() or clean_email.split("@")[0],
            "is_existing_user": bool(existing_user_id),
        },
    )
    return {
        "challenge_id": challenge_id,
        "options": json.loads(options_to_json(options)),
    }


def finish_passkey_registration(
    db: NeonDB,
    challenge_id: str,
    credential_json: dict[str, Any],
    device_name: str,
    rp_id: str,
    expected_origin: str,
) -> tuple[dict[str, Any], str | None]:
    """Verify WebAuthn registration, create/update user & credential, and return (user_row, recovery_code)."""
    from webauthn import verify_registration_response

    ch_row = _consume_challenge(db, challenge_id, purpose="register")
    if not ch_row:
        raise ValueError("Passkey challenge expired or already used. Please try again.")

    verified = verify_registration_response(
        credential=credential_json,
        expected_challenge=ch_row["challenge_bytes"],
        expected_rp_id=rp_id,
        expected_origin=expected_origin,
    )

    meta = ch_row["payload_json"]
    user_id = ch_row["user_id"]
    email = meta["email"]
    display_name = meta["display_name"]
    is_existing = bool(meta.get("is_existing_user"))

    recovery_code: str | None = None
    if not is_existing:
        recovery_code = generate_recovery_code()
        rec_hash = hash_recovery_code(recovery_code)
        db.query(
            """
            INSERT INTO users (id, email, display_name, recovery_hash)
            VALUES ($1, $2, $3, $4)
            """,
            [user_id, email, display_name, rec_hash],
        )

    cred_id_b64 = _b64u_encode(verified.credential_id)
    pub_key_b64 = _b64u_encode(verified.credential_public_key)
    db.query(
        """
        INSERT INTO user_credentials (id, user_id, credential_id, public_key, sign_count, device_name)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        [
            f"cred_{uuid.uuid4().hex[:16]}",
            user_id,
            cred_id_b64,
            pub_key_b64,
            int(verified.sign_count),
            (device_name or "This device")[:64],
        ],
    )
    return {"id": user_id, "email": email, "display_name": display_name}, recovery_code


def begin_passkey_login(db: NeonDB, rp_id: str, email: str | None = None) -> dict[str, Any]:
    """Generate WebAuthn authentication options (supports discoverable resident keys or email-scoped)."""
    from webauthn import generate_authentication_options
    from webauthn.helpers import options_to_json
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement

    allow_creds: list[PublicKeyCredentialDescriptor] | None = None
    user_id: str | None = None
    if email and email.strip():
        clean_email = email.strip().lower()
        rows = db.query(
            """
            SELECT u.id AS user_id, c.credential_id
            FROM users u
            JOIN user_credentials c ON c.user_id = u.id
            WHERE u.email = $1
            """,
            [clean_email],
        )
        if not rows:
            raise ValueError("No passkey found for that email. Use your Recovery Code if you switched devices.")
        user_id = rows[0]["user_id"]
        allow_creds = [PublicKeyCredentialDescriptor(id=_b64u_decode(r["credential_id"])) for r in rows]

    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=allow_creds,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    challenge_id = _store_challenge(db, options.challenge, purpose="login", user_id=user_id)
    return {
        "challenge_id": challenge_id,
        "options": json.loads(options_to_json(options)),
    }


def finish_passkey_login(
    db: NeonDB,
    challenge_id: str,
    credential_json: dict[str, Any],
    rp_id: str,
    expected_origin: str,
) -> dict[str, Any]:
    """Verify WebAuthn assertion, increment sign_count, and return authenticated user row."""
    from webauthn import verify_authentication_response

    ch_row = _consume_challenge(db, challenge_id, purpose="login")
    if not ch_row:
        raise ValueError("Passkey login challenge expired or already used.")

    raw_id = str(credential_json.get("id") or credential_json.get("rawId") or "")
    if not raw_id:
        raise ValueError("Missing credential ID.")

    cred_rows = db.query(
        """
        SELECT c.id AS row_id, c.user_id, c.public_key, c.sign_count, u.email, u.display_name
        FROM user_credentials c
        JOIN users u ON u.id = c.user_id
        WHERE c.credential_id = $1
        """,
        [raw_id],
    )
    if not cred_rows:
        raise ValueError("Unrecognized passkey. Try your Recovery Code instead.")
    cred = cred_rows[0]

    verified = verify_authentication_response(
        credential=credential_json,
        expected_challenge=ch_row["challenge_bytes"],
        expected_rp_id=rp_id,
        expected_origin=expected_origin,
        credential_public_key=_b64u_decode(cred["public_key"]),
        credential_current_sign_count=int(cred["sign_count"]),
    )

    db.query(
        "UPDATE user_credentials SET sign_count = $2 WHERE id = $1",
        [cred["row_id"], int(verified.new_sign_count)],
    )
    return {
        "id": cred["user_id"],
        "email": cred["email"],
        "display_name": cred["display_name"],
    }


def recover_account_with_code(db: NeonDB, email: str, recovery_code: str) -> tuple[dict[str, Any], str]:
    """Verify 1-time recovery code, rotate it to a fresh recovery code, and return (user_row, new_code)."""
    clean_email = email.strip().lower()
    rows = db.query(
        "SELECT id, email, display_name, recovery_hash FROM users WHERE email = $1",
        [clean_email],
    )
    if not rows or not verify_recovery_code(recovery_code, rows[0].get("recovery_hash") or ""):
        raise ValueError("Invalid email or recovery code.")

    user_row = rows[0]
    new_code = generate_recovery_code()
    db.query(
        "UPDATE users SET recovery_hash = $2 WHERE id = $1",
        [user_row["id"], hash_recovery_code(new_code)],
    )
    return {
        "id": user_row["id"],
        "email": user_row["email"],
        "display_name": user_row["display_name"],
    }, new_code


def build_google_auth_redirect(
    origin: str,
    mode: str = "login",
    user_id: str | None = None,
    secure: bool = True,
) -> tuple[str, str]:
    """Build Google OAuth2 PKCE redirect URL and signed HttpOnly state cookie."""
    cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        raise RuntimeError("Google Sign-In is not configured on this deployment.")

    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(24)
    scopes = (
        "openid email profile https://www.googleapis.com/auth/gmail.readonly"
        if mode == "gmail_connect"
        else "openid email profile"
    )
    redirect_uri = f"{origin.rstrip('/')}/api/auth/google/callback"
    params = {
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "include_granted_scopes": "true",
    }
    if mode == "gmail_connect":
        params["access_type"] = "offline"
        params["prompt"] = "consent"

    state_tok = sign_token(
        {"state": state, "verifier": verifier, "mode": mode, "uid": user_id, "redirect_uri": redirect_uri},
        ttl_sec=600,
    )
    cookie_hdr = build_cookie_header(OAUTH_STATE_COOKIE_NAME, state_tok, max_age=600, secure=secure)
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}", cookie_hdr


def handle_google_callback(
    db: NeonDB,
    code: str,
    state: str,
    state_cookie: str | None,
) -> dict[str, Any]:
    """Validate OAuth state + PKCE, upsert Google user or encrypted Gmail refresh token."""
    state_data = verify_token(state_cookie or "")
    if not state_data or not hmac.compare_digest(str(state_data.get("state", "")), str(state)):
        raise ValueError("Invalid or expired OAuth state.")

    cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    tok_resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": cid,
            "client_secret": csec,
            "code": code,
            "code_verifier": state_data["verifier"],
            "redirect_uri": state_data["redirect_uri"],
            "grant_type": "authorization_code",
        },
        timeout=(5, 15),
    )
    tok_resp.raise_for_status()
    tok_json = tok_resp.json()
    access_token = tok_json.get("access_token")
    if not access_token:
        raise ValueError("Google token exchange did not return access_token.")

    ui_resp = requests.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=(5, 15),
    )
    ui_resp.raise_for_status()
    profile = ui_resp.json()
    email = str(profile.get("email") or "").strip().lower()
    sub = str(profile.get("sub") or "").strip()
    name = str(profile.get("name") or email.split("@")[0]).strip()
    if not email or not sub:
        raise ValueError("Google profile missing verified email or subject.")

    mode = state_data.get("mode", "login")
    if mode == "gmail_connect" and state_data.get("uid"):
        uid = state_data["uid"]
        refresh_tok = tok_json.get("refresh_token")
        if not refresh_tok:
            raise ValueError("Google did not return a refresh token; please re-consent with offline access.")
        enc_tok = encrypt_secret(refresh_tok)
        db.query(
            """
            INSERT INTO user_connections (id, user_id, provider, account_email, encrypted_refresh_token, scopes, status)
            VALUES ($1, $2, 'google_gmail', $3, $4, $5, 'active')
            ON CONFLICT (user_id, provider, account_email) DO UPDATE SET
              encrypted_refresh_token = $4,
              scopes = $5,
              status = 'active'
            """,
            [f"conn_{uuid.uuid4().hex[:14]}", uid, email, enc_tok, str(tok_json.get("scope") or "")],
        )
        return {"id": uid, "email": email, "display_name": name}

    existing = db.query("SELECT id, email, display_name FROM users WHERE google_sub = $1 OR email = $2", [sub, email])
    if existing:
        row = existing[0]
        db.query("UPDATE users SET google_sub = COALESCE(google_sub, $2) WHERE id = $1", [row["id"], sub])
        return {"id": row["id"], "email": row["email"], "display_name": row.get("display_name") or name}

    new_uid = f"usr_{uuid.uuid4().hex[:16]}"
    db.query(
        "INSERT INTO users (id, email, display_name, google_sub) VALUES ($1, $2, $3, $4)",
        [new_uid, email, name, sub],
    )
    return {"id": new_uid, "email": email, "display_name": name}
