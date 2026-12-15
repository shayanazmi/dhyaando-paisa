"""Generalized, zero-PII Gmail REST API SIP allotment sync driven by user config_json."""

from __future__ import annotations

import base64
import hashlib
import html
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import requests

logger = logging.getLogger(__name__)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
STAMP_DUTY_RATE = 0.00005

CDSL_TX_RE = re.compile(
    r"\b(INF[A-Z0-9]{9})\b\s+([\d,]+\.\d+)\s+Credit\s+(\d{2}/\d{2}/\d{4})",
    re.IGNORECASE,
)


def build_scheme_matchers(config_json: dict[str, Any]) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Build ISIN->scheme_code map and (scheme_code, alias) list from user's config_json."""
    isin_map: dict[str, str] = {}
    aliases: list[tuple[str, str]] = []
    for fund in config_json.get("funds", []):
        code = str(fund.get("scheme_code", "")).strip()
        if not code:
            continue
        isin = str(fund.get("isin") or "").strip().upper()
        if isin:
            isin_map[isin] = code
        raw_aliases = list(fund.get("email_aliases") or [])
        for name_key in ("full_name", "short_name"):
            val = str(fund.get(name_key) or "").strip()
            if val:
                raw_aliases.append(val)
        for alias in raw_aliases:
            clean = str(alias).strip().lower()
            if len(clean) >= 4:
                aliases.append((code, clean))
    return isin_map, aliases


def _decode_payload_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    body_data = (payload.get("body") or {}).get("data")
    if body_data:
        pad = "=" * (-len(body_data) % 4)
        chunks.append(base64.urlsafe_b64decode(body_data + pad).decode("utf-8", errors="ignore"))
    for part in payload.get("parts") or []:
        chunks.append(_decode_payload_text(part))
    combined = "\n".join(chunks)
    combined = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", combined, flags=re.I | re.S)
    combined = html.unescape(re.sub(r"<[^>]+>", " ", combined))
    return re.sub(r"\s+", " ", combined).strip()


def _match_scheme_code(text: str, isin_map: dict[str, str], aliases: list[tuple[str, str]]) -> str | None:
    upper = text.upper()
    for isin, code in isin_map.items():
        if isin in upper:
            return code
    low = text.lower()
    for code, needle in aliases:
        if needle in low:
            return code
    return None


def parse_allotment_email_text(
    text: str,
    email_date: str,
    isin_map: dict[str, str],
    aliases: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Extract PII-free SIP allotment events from a single email body."""
    events: list[dict[str, Any]] = []
    cdsl_matches = CDSL_TX_RE.findall(text)
    if cdsl_matches:
        for isin, units_str, dt_str in cdsl_matches:
            code = isin_map.get(isin.upper())
            if not code:
                continue
            try:
                order_dt = datetime.strptime(dt_str, "%d/%m/%Y").strftime("%Y-%m-%d")
                units = round(float(units_str.replace(",", "")), 4)
            except ValueError:
                continue
            if units > 0:
                events.append({"scheme_code": code, "date": order_dt, "units": units, "source": "cdsl"})
        if events:
            return events

    code = _match_scheme_code(text, isin_map, aliases)
    if not code:
        return []

    units_m = re.search(r"units\s*(?:allotted|:)?\s*([\d,]+\.\d{2,4})", text, re.I)
    nav_m = re.search(r"nav\s*(?:rs\.?|₹|:)?\s*([\d,]+\.\d{2,4})", text, re.I)
    amt_m = re.search(r"(?:amount|net\s*amount|invested)\s*(?:rs\.?|₹|:)?\s*([\d,]+(?:\.\d{1,2})?)", text, re.I)
    dt_m = re.search(r"(\d{2}[-/][A-Za-z]{3}[-/]\d{4}|\d{2}[-/]\d{2}[-/]\d{4})", text)

    units = round(float(units_m.group(1).replace(",", "")), 4) if units_m else 0.0
    nav = round(float(nav_m.group(1).replace(",", "")), 4) if nav_m else 0.0
    gross = round(float(amt_m.group(1).replace(",", "")), 2) if amt_m else 0.0
    if units <= 0 and (gross <= 0 or nav <= 0):
        return []
    if units <= 0 and gross > 0 and nav > 0:
        units = round((gross * (1.0 - STAMP_DUTY_RATE)) / nav, 4)

    order_dt = email_date
    if dt_m:
        raw_dt = dt_m.group(1).replace("/", "-")
        for fmt in ("%d-%b-%Y", "%d-%m-%Y"):
            try:
                order_dt = datetime.strptime(raw_dt, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

    events.append(
        {
            "scheme_code": code,
            "date": order_dt,
            "units": units,
            "nav": nav or None,
            "gross_inr": gross or None,
            "source": "email",
        }
    )
    return events


def refresh_google_access_token(
    refresh_token: str,
    client_id: str | None = None,
    client_secret: str | None = None,
) -> str:
    """Exchange a Google OAuth2 refresh_token for a short-lived access_token."""
    cid = client_id or os.environ.get("GOOGLE_CLIENT_ID", "")
    csec = client_secret or os.environ.get("GOOGLE_CLIENT_SECRET", "")
    if not cid or not csec:
        raise RuntimeError("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET not configured")
    resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": cid,
            "client_secret": csec,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=(5, 15),
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("Google token refresh did not return access_token")
    return str(token)


def fetch_gmail_allotment_events(
    refresh_token: str,
    config_json: dict[str, Any],
    days: int = 60,
    max_messages: int = 40,
) -> list[dict[str, Any]]:
    """Fetch recent Groww/RTA/CDSL allotment emails via Gmail REST API and strip all PII."""
    access_token = refresh_google_access_token(refresh_token)
    isin_map, aliases = build_scheme_matchers(config_json)
    if not isin_map and not aliases:
        return []

    after_dt = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y/%m/%d")
    query = f"after:{after_dt} (allotment OR SIP OR CDSL OR CAMS OR KFintech OR Groww)"
    headers = {"Authorization": f"Bearer {access_token}"}

    list_resp = requests.get(
        f"{GMAIL_API_BASE}/messages",
        headers=headers,
        params={"q": query, "maxResults": max_messages},
        timeout=(5, 15),
    )
    list_resp.raise_for_status()
    messages = list_resp.json().get("messages") or []

    events: list[dict[str, Any]] = []
    for msg in messages:
        msg_id = msg.get("id")
        if not msg_id:
            continue
        m_resp = requests.get(
            f"{GMAIL_API_BASE}/messages/{msg_id}",
            headers=headers,
            params={"format": "full"},
            timeout=(5, 15),
        )
        if m_resp.status_code != 200:
            continue
        payload = m_resp.json()
        internal_ms = int(payload.get("internalDate") or 0)
        email_date = (
            datetime.fromtimestamp(internal_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            if internal_ms
            else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        )
        for hdr in (payload.get("payload") or {}).get("headers") or []:
            if str(hdr.get("name", "")).lower() == "date" and hdr.get("value"):
                try:
                    email_date = parsedate_to_datetime(hdr["value"]).strftime("%Y-%m-%d")
                except Exception:
                    pass
        body_text = _decode_payload_text(payload.get("payload") or {})
        events.extend(parse_allotment_email_text(body_text, email_date, isin_map, aliases))
    return events


def build_public_tx_id(code: str, date_str: str, net_inr: float, nav: float, units: float, existing_ids: set[str]) -> str:
    """Generate deterministic, collision-free, zero-PII tx_id."""
    canonical = f"{code}|{date_str[:10]}|{round(net_inr, 2):.2f}|{round(nav, 4):.4f}|{round(units, 4):.4f}"
    fp8 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
    base_id = f"{code}:{date_str[:10]}:tx:{fp8}"
    if base_id not in existing_ids:
        return base_id
    seq = 2
    while f"{base_id}-{seq}" in existing_ids:
        seq += 1
    return f"{base_id}-{seq}"


def merge_events_into_ledger(
    ledger_seed: dict[str, Any],
    events: list[dict[str, Any]],
    provenance: str = "gmail_verified",
) -> tuple[dict[str, Any], int, int]:
    """Idempotently merge allotment events into ledger_seed, upgrading auto_sip_est lots."""
    import copy

    out = copy.deepcopy(ledger_seed)
    holdings = out.setdefault("holdings", {})
    added = 0
    upgraded = 0

    for ev in events:
        code = str(ev.get("scheme_code") or "")
        date_str = str(ev.get("date") or "")[:10]
        units = round(float(ev.get("units") or 0.0), 4)
        if not code or not date_str or units <= 0:
            continue
        h = holdings.setdefault(code, {"scheme_code": code, "lots": []})
        lots = h.setdefault("lots", [])
        existing_ids = {lot["tx_id"] for lot in lots}

        nav = round(float(ev.get("nav") or 0.0), 4)
        gross = round(float(ev.get("gross_inr") or (units * nav if nav > 0 else 0.0)), 2)
        net = round(float(ev.get("net_inr") or (gross * (1.0 - STAMP_DUTY_RATE) if gross > 0 else 0.0)), 2)
        if nav <= 0 and net > 0:
            nav = round(net / units, 4)

        ev_dt = datetime.strptime(date_str, "%Y-%m-%d").date()
        matched_idx: int | None = None
        action: str | None = None

        for idx, lot in enumerate(lots):
            lot_dt = datetime.strptime(lot["date"][:10], "%Y-%m-%d").date()
            if lot.get("provenance") == "auto_sip_est" and abs((lot_dt - ev_dt).days) <= 6:
                if abs(float(lot["units"]) - units) <= 0.02 or (net > 0 and abs(float(lot["net_inr"]) - net) <= 2.0):
                    matched_idx, action = idx, "upgrade"
                    break
            elif lot.get("provenance") in ("seed_verified", "gmail_verified", "cas_verified"):
                if abs((lot_dt - ev_dt).days) <= 2 and abs(float(lot["units"]) - units) <= 0.002:
                    matched_idx, action = idx, "skip"
                    break

        if action == "skip":
            continue
        if action == "upgrade" and matched_idx is not None:
            old = lots[matched_idx]
            lots[matched_idx] = {
                "tx_id": old["tx_id"],
                "date": date_str,
                "gross_inr": gross or old["gross_inr"],
                "net_inr": net or old["net_inr"],
                "nav": nav or old["nav"],
                "units": units,
                "provenance": provenance,
            }
            upgraded += 1
        else:
            tx_id = build_public_tx_id(code, date_str, net, nav, units, existing_ids)
            lots.append(
                {
                    "tx_id": tx_id,
                    "date": date_str,
                    "gross_inr": gross,
                    "net_inr": net,
                    "nav": nav,
                    "units": units,
                    "provenance": provenance,
                }
            )
            added += 1

    return out, added, upgraded
