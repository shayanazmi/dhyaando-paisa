"""In-memory, zero-PII CAMS/KFintech CAS PDF & Broker CSV importer with universal AMFI ISIN resolution."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from datetime import datetime
from statistics import median
from typing import Any

import requests
from pypdf import PdfReader

from calm_signal.providers.amfi import AMFI_NAVALL_URL, REQUEST_TIMEOUT
from calm_signal.providers.gmail_sync import build_scheme_matchers

ISIN_RE = re.compile(r"\b(INF[A-Z0-9]{9})\b", re.IGNORECASE)
# Matches CAMS/KFintech CAS transaction rows (allows parenthesized negatives like (1,234.56))
CAS_TX_LINE_RE = re.compile(
    r"^(\d{2}-[A-Za-z]{3}-\d{4})\s+(.+?)\s+(\(?[-+]?[\d,]+\.\d{2}\)?)\s+(\(?[-+]?[\d,]+\.\d{3,4}\)?)\s+([\d,]+\.\d{2,4})\s+(\(?[-+]?[\d,]+\.\d{3,4}\)?)$"
)
MFAPI_SEARCH_URL = "https://api.mfapi.in/mf/search"

OUTFLOW_KEYWORDS = ("redemption", "switch out", "switch-out", "stp out", "stp-out", "swp", "sell", "redeem")


class WrongCasPasswordError(ValueError):
    """Raised when a password-protected CAS PDF cannot be decrypted with the provided password."""


class RasterizedPdfError(ValueError):
    """Raised when an uploaded PDF has no extractable text layer (e.g. Print-to-PDF or scan)."""


def _parse_signed_num(raw: str) -> float:
    s = raw.strip()
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    val = float(s.replace(",", ""))
    return -abs(val) if neg else val


def _parse_flex_date(raw: str) -> str | None:
    clean = raw.strip()[:20]
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(clean[:11] if "-" in clean or "/" in clean else clean, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def infer_category_and_tri(scheme_name: str) -> tuple[str, str]:
    """Infer mutual fund category and AMFI TRI proxy scheme code from official scheme name."""
    low = scheme_name.lower()
    if "small cap" in low or "small-cap" in low or "smallcap" in low:
        return "Small Cap", "147623"
    if "mid cap" in low or "mid-cap" in low or "midcap" in low:
        return "Mid Cap", "147622"
    if "esg" in low or "ethical" in low:
        return "Thematic ESG", "147666"
    if "large" in low or "bluechip" in low or "top 100" in low or "nifty 100" in low:
        return "Large Cap", "147666"
    if "flexi" in low or "multi cap" in low or "multicap" in low:
        return "Flexi Cap", "147666"
    if "elss" in low or "tax" in low:
        return "ELSS", "147666"
    if "index" in low or "nifty 50" in low:
        return "Index", "120716"
    return "Equity", "120716"


def parse_scheme_plan_option(scheme_name: str) -> tuple[str, str]:
    """Extract explicit Plan (Direct/Regular) and Option (Growth/IDCW) from official AMFI scheme name."""
    low = scheme_name.lower()
    plan = "Direct" if "direct" in low else ("Regular" if "regular" in low else "Unknown")
    option = "IDCW" if any(k in low for k in ("idcw", "dividend", "payout", "reinvest")) else ("Growth" if "growth" in low else "Unknown")
    return plan, option


def make_short_name(full_name: str) -> str:
    """Create a concise readable short name from a full AMFI scheme name."""
    cleaned = re.sub(r"\s*-\s*(direct|regular)\s*(plan)?\s*-?\s*(growth|idcw)?.*$", "", full_name, flags=re.I)
    cleaned = re.sub(r"\s+(mutual fund|fund)\b", "", cleaned, flags=re.I).strip(" -")
    words = cleaned.split()
    return " ".join(words[:3]) if words else full_name[:28]


def parse_navall_isin_directory(text: str) -> dict[str, dict[str, str]]:
    """Header-aware parser building `{ISIN: {'scheme_code': ..., 'scheme_name': ...}}` from AMFI NAVAll.txt."""
    lines = text.splitlines()
    code_idx: int | None = None
    name_idx: int | None = None
    isin_indices: list[int] = []

    for line in lines[:30]:
        if ";" not in line:
            continue
        cols = [c.strip().lower() for c in line.split(";")]
        if "scheme code" in cols and "scheme name" in cols:
            code_idx = cols.index("scheme code")
            name_idx = cols.index("scheme name")
            isin_indices = [i for i, col in enumerate(cols) if "isin" in col]
            break

    if code_idx is None or name_idx is None or not isin_indices:
        return {}

    directory: dict[str, dict[str, str]] = {}
    min_len = max([code_idx, name_idx, *isin_indices]) + 1
    for line in lines:
        if ";" not in line:
            continue
        parts = line.split(";")
        if len(parts) < min_len:
            continue
        code = parts[code_idx].strip()
        name = parts[name_idx].strip()
        if not code.isdigit():
            continue
        for idx in isin_indices:
            isin = parts[idx].strip().upper()
            if ISIN_RE.fullmatch(isin):
                directory[isin] = {"scheme_code": code, "scheme_name": name}
    return directory


def _apply_fifo_outflow(lots: list[dict[str, Any]], units_to_redeem: float) -> int:
    """Reduce existing lots FIFO when a redemption/switch-out occurs; return count of lots consumed/reduced."""
    remaining = round(abs(units_to_redeem), 4)
    touched = 0
    for lot in lots:
        if remaining <= 1e-6:
            break
        avail = float(lot["units"])
        if avail <= 0:
            continue
        touched += 1
        if avail <= remaining + 1e-6:
            remaining = round(remaining - avail, 4)
            lot["units"] = 0.0
            lot["net_inr"] = 0.0
            lot["gross_inr"] = 0.0
        else:
            ratio = (avail - remaining) / avail
            lot["units"] = round(avail - remaining, 4)
            lot["net_inr"] = round(float(lot["net_inr"]) * ratio, 2)
            lot["gross_inr"] = round(float(lot["gross_inr"]) * ratio, 2)
            remaining = 0.0
    return touched


def _mask_folio(raw_folio: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9]", "", raw_folio or "")
    if not clean:
        return ""
    return f"***{clean[-4:]}" if len(clean) > 4 else clean


def deduplicate_lots(existing_lots: list[dict[str, Any]], incoming_lots: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Filter incoming lots against existing lots using an idempotent transaction fingerprint."""
    seen: set[tuple[str, float, float, str]] = {
        (
            str(lot_item.get("date") or "")[:10],
            round(float(lot_item.get("net_inr") or 0.0), 2),
            round(float(lot_item.get("units") or 0.0), 4),
            str(lot_item.get("folio_ref") or ""),
        )
        for lot_item in existing_lots
    }
    unique: list[dict[str, Any]] = []
    skipped = 0
    for lot in incoming_lots:
        fp = (
            str(lot.get("date") or "")[:10],
            round(float(lot.get("net_inr") or lot.get("amt") or 0.0), 2),
            round(float(lot.get("units") or 0.0), 4),
            str(lot.get("folio_ref") or ""),
        )
        if fp in seen:
            skipped += 1
            continue
        seen.add(fp)
        unique.append(lot)
    return unique, skipped


def parse_cas_pdf_bytes(
    pdf_bytes: bytes,
    password: str,
    config_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Decrypt & parse CAMS/KFintech CAS PDF strictly in-memory; handles redemptions, folios & raster checks."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    if reader.is_encrypted:
        res = reader.decrypt(password or "")
        if res == 0:
            raise WrongCasPasswordError("Incorrect CAS PDF password.")

    full_text = "\n".join((page.extract_text() or "") for page in reader.pages)
    if len(full_text.strip()) < 40:
        raise RasterizedPdfError(
            "This PDF has no extractable text (likely a scan or Print-to-PDF). "
            "Please upload the original password-protected CAS PDF emailed by CAMS/KFintech, or enter holdings manually."
        )

    isin_map, aliases = build_scheme_matchers(config_json or {})
    current_isin: str | None = None
    current_code: str | None = None
    current_name: str = ""
    current_folio: str = ""
    is_segregated = False
    warnings: list[str] = []
    recent_headers: list[str] = []

    raw_events: list[dict[str, Any]] = []
    discovered_schemes: dict[str, dict[str, str]] = {}

    for raw_line in full_text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue

        low_line = line.lower()
        if "opening unit balance" in low_line or "closing unit balance" in low_line:
            continue

        folio_m = re.search(r"\bfolio\s*(?:no\.?)?\s*[:\-]?\s*([A-Za-z0-9/\-]+)", line, re.I)
        if folio_m:
            current_folio = _mask_folio(folio_m.group(1))

        if "segregated" in low_line or "side pocket" in low_line:
            is_segregated = True
            if "Segregated / side-pocket folio detected and skipped." not in warnings:
                warnings.append("Segregated / side-pocket folio detected and skipped.")

        isin_m = ISIN_RE.search(line)
        if isin_m:
            current_isin = isin_m.group(1).upper()
            is_segregated = "segregated" in low_line or "side pocket" in low_line
            header_ctx = " ".join([*recent_headers[-2:], line])
            clean_title = re.sub(r"\bISIN\s*:?\s*INF[A-Z0-9]{9}\b", "", header_ctx, flags=re.I)
            clean_title = re.sub(r"\bRegistrar\s*:.*$", "", clean_title, flags=re.I).strip(" -|")
            current_name = clean_title[:120] or current_isin

            current_code = isin_map.get(current_isin)
            if not current_code:
                low = header_ctx.lower()
                for code, needle in aliases:
                    if needle in low:
                        current_code = code
                        break
            key = f"{current_code or current_isin}::{current_folio}" if current_folio else (current_code or current_isin)
            discovered_schemes.setdefault(
                key,
                {
                    "scheme_code": current_code or "",
                    "isin": current_isin,
                    "scheme_name": current_name,
                    "folio_ref": current_folio,
                },
            )
            recent_headers.clear()
            continue

        tx_m = CAS_TX_LINE_RE.match(line)
        if tx_m:
            if is_segregated or not (current_code or current_isin):
                continue
            dt_raw, desc, amt_raw, units_raw, nav_raw, _bal = tx_m.groups()
            dt_iso = _parse_flex_date(dt_raw)
            if not dt_iso:
                continue
            try:
                amt = _parse_signed_num(amt_raw)
                units = _parse_signed_num(units_raw)
                nav = round(abs(_parse_signed_num(nav_raw)), 4)
            except ValueError:
                continue

            low_desc = desc.lower()
            is_outflow = any(kw in low_desc for kw in OUTFLOW_KEYWORDS) or units < 0 or amt < 0
            if abs(units) <= 0:
                continue
            raw_events.append(
                {
                    "scheme_code": current_code or "",
                    "isin": current_isin or "",
                    "scheme_name": current_name or current_isin or "",
                    "folio_ref": current_folio,
                    "date": dt_iso,
                    "amt": round(abs(amt), 2),
                    "units": round(abs(units), 4),
                    "nav": nav,
                    "is_outflow": is_outflow,
                    "source": "cas_pdf",
                }
            )
        else:
            recent_headers.append(line)
            if len(recent_headers) > 3:
                recent_headers.pop(0)

    if not raw_events and not discovered_schemes:
        raise ValueError(
            "Unsupported or unrecognized PDF statement. Currently only CAMS/KFintech CAS PDFs are supported; "
            "please use 'Enter holdings manually' to add your funds."
        )

    all_lots, redemptions_applied = _collapse_events_with_fifo(raw_events)
    lots = [lot for lot in all_lots if lot.get("scheme_code")]
    pending_unmapped_lots = [lot for lot in all_lots if not lot.get("scheme_code")]
    unmapped_isins = sorted(
        {lot["isin"] for lot in pending_unmapped_lots if lot.get("isin")}
    )
    return {
        "lots": lots,
        "pending_unmapped_lots": pending_unmapped_lots,
        "unmapped_isins": unmapped_isins,
        "discovered_schemes": list(discovered_schemes.values()),
        "lot_count": len(lots),
        "redemptions_applied": redemptions_applied,
        "warnings": warnings,
    }


def _collapse_events_with_fifo(raw_events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Group events by scheme/ISIN, sort chronologically, and apply FIFO lot reductions on outflows."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in raw_events:
        key = ev.get("scheme_code") or ev.get("isin") or ev.get("scheme_name") or "unknown"
        grouped[key].append(ev)

    final_lots: list[dict[str, Any]] = []
    redemptions_applied = 0
    for _, ev_list in grouped.items():
        ev_list.sort(key=lambda x: x["date"])
        active_lots: list[dict[str, Any]] = []
        for ev in ev_list:
            if ev["is_outflow"]:
                _apply_fifo_outflow(active_lots, ev["units"])
                redemptions_applied += 1
            else:
                amt = ev["amt"]
                units = ev["units"]
                nav = ev["nav"] or (round(amt / units, 4) if units > 0 else 0.0)
                active_lots.append(
                    {
                        "scheme_code": ev.get("scheme_code") or "",
                        "isin": ev.get("isin") or "",
                        "scheme_name": ev.get("scheme_name") or "",
                        "date": ev["date"],
                        "gross_inr": amt,
                        "net_inr": amt,
                        "nav": nav,
                        "units": units,
                        "source": ev.get("source", "cas_pdf"),
                    }
                )
        final_lots.extend(lot for lot in active_lots if float(lot["units"]) > 1e-4)

    final_lots.sort(key=lambda x: (x["date"], x.get("scheme_code") or x.get("isin") or ""))
    return final_lots, redemptions_applied


def parse_broker_csv_text(csv_text: str, config_json: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse broker-exported CSV text (Groww/Coin/Kuvera/MFCentral) with FIFO redemptions & ISIN capture."""
    isin_map, aliases = build_scheme_matchers(config_json or {})
    reader = csv.DictReader(io.StringIO(csv_text))
    raw_events: list[dict[str, Any]] = []
    discovered: dict[str, dict[str, str]] = {}

    for row in reader:
        norm = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        code = norm.get("scheme_code") or norm.get("amfi_code") or ""
        isin = (norm.get("isin") or "").upper()
        scheme_name = norm.get("scheme_name") or norm.get("fund") or norm.get("scheme") or ""
        tx_type = (norm.get("type") or norm.get("transaction_type") or "").lower()

        if not code and isin:
            code = isin_map.get(isin, "")
        if not code and scheme_name:
            low_name = scheme_name.lower()
            for c, needle in aliases:
                if needle in low_name:
                    code = c
                    break

        date_raw = norm.get("date") or norm.get("order_date") or norm.get("transaction_date") or ""
        dt_iso = _parse_flex_date(date_raw)
        if not dt_iso:
            continue

        try:
            units = _parse_signed_num(norm.get("units") or "0")
            amt = _parse_signed_num(norm.get("amount") or norm.get("net_inr") or norm.get("invested") or "0")
            nav = abs(_parse_signed_num(norm.get("nav") or "0"))
        except ValueError:
            continue

        if abs(units) <= 0:
            continue
        is_outflow = any(kw in tx_type for kw in OUTFLOW_KEYWORDS) or units < 0 or amt < 0
        key = code or isin or scheme_name
        if key:
            discovered.setdefault(
                key,
                {"scheme_code": code, "isin": isin, "scheme_name": scheme_name or isin or code},
            )
        raw_events.append(
            {
                "scheme_code": code,
                "isin": isin,
                "scheme_name": scheme_name or isin or code,
                "date": dt_iso,
                "amt": round(abs(amt), 2),
                "units": round(abs(units), 4),
                "nav": round(nav, 4),
                "is_outflow": is_outflow,
                "source": "broker_csv",
            }
        )

    all_lots, redemptions_applied = _collapse_events_with_fifo(raw_events)
    lots = [lot for lot in all_lots if lot.get("scheme_code")]
    pending_unmapped_lots = [lot for lot in all_lots if not lot.get("scheme_code")]
    unmapped = sorted(
        {lot["isin"] or lot["scheme_name"] for lot in pending_unmapped_lots if (lot.get("isin") or lot.get("scheme_name"))}
    )
    return {
        "lots": lots,
        "pending_unmapped_lots": pending_unmapped_lots,
        "unmapped": unmapped,
        "discovered_schemes": list(discovered.values()),
        "lot_count": len(lots),
        "redemptions_applied": redemptions_applied,
        "warnings": [],
    }


def _search_mfapi_by_name(query: str, session: requests.Session) -> dict[str, str] | None:
    cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", query).strip()
    words = [w for w in cleaned.split() if len(w) > 2][:4]
    if not words:
        return None
    try:
        resp = session.get(MFAPI_SEARCH_URL, params={"q": " ".join(words)}, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list) or not items:
            return None
        # Prefer Direct Plan Growth
        for item in items:
            nm = str(item.get("schemeName") or "").lower()
            if "direct" in nm and "growth" in nm:
                return {"scheme_code": str(item["schemeCode"]), "scheme_name": str(item["schemeName"])}
        first = items[0]
        return {"scheme_code": str(first["schemeCode"]), "scheme_name": str(first["schemeName"])}
    except Exception:
        return None


def resolve_imported_schemes(
    parsed_result: dict[str, Any],
    navall_directory: dict[str, dict[str, str]] | None = None,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Resolve unknown ISINs/names to AMFI scheme codes and build editable `suggested_funds` for UI Preview."""
    lots = list(parsed_result.get("lots", [])) + list(parsed_result.get("pending_unmapped_lots", []))
    needs_lookup = any(not lot.get("scheme_code") for lot in lots)

    directory = navall_directory
    sess = session or requests.Session()
    if directory is None and needs_lookup:
        try:
            resp = sess.get(AMFI_NAVALL_URL, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            directory = parse_navall_isin_directory(resp.text)
        except Exception:
            directory = {}
    directory = directory or {}

    name_cache: dict[str, dict[str, str] | None] = {}
    resolved_names: dict[str, str] = {}
    unresolved: set[str] = set()

    for lot in lots:
        code = str(lot.get("scheme_code") or "").strip()
        isin = str(lot.get("isin") or "").strip().upper()
        raw_name = str(lot.get("scheme_name") or "").strip()

        if not code and isin and isin in directory:
            hit = directory[isin]
            code = hit["scheme_code"]
            raw_name = hit["scheme_name"] or raw_name
        elif not code and raw_name:
            if raw_name not in name_cache:
                name_cache[raw_name] = _search_mfapi_by_name(raw_name, sess)
            hit = name_cache[raw_name]
            if hit:
                code = hit["scheme_code"]
                raw_name = hit["scheme_name"] or raw_name

        if code:
            lot["scheme_code"] = code
            if raw_name:
                resolved_names[code] = raw_name
        else:
            unresolved.add(isin or raw_name or "unknown")

    # Build suggested_funds summary from resolved lots for UI editing
    by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for lot in lots:
        if lot.get("scheme_code"):
            by_code[lot["scheme_code"]].append(lot)

    total_invested = sum(float(lot_item.get("net_inr") or 0.0) for lots_c in by_code.values() for lot_item in lots_c) or 1.0
    suggested_funds: list[dict[str, Any]] = []
    for idx, (code, c_lots) in enumerate(by_code.items()):
        full_name = resolved_names.get(code) or c_lots[-1].get("scheme_name") or f"Scheme {code}"
        category, tri_proxy = infer_category_and_tri(full_name)
        recent_amts = [float(lot_item["net_inr"]) for lot_item in c_lots[-3:] if float(lot_item.get("net_inr") or 0) > 0]
        sip_est = round(median(recent_amts), 0) if recent_amts else 1000.0
        days = [max(1, min(28, int(lot_item["date"][8:10]))) for lot_item in c_lots[-6:] if len(lot_item.get("date", "")) >= 10]
        sip_day = Counter(days).most_common(1)[0][0] if days else 5
        fund_inv = sum(float(lot_item.get("net_inr") or 0.0) for lot_item in c_lots)
        wt = round((fund_inv / total_invested) * 100.0, 1)
        suggested_funds.append(
            {
                "scheme_code": code,
                "isin": c_lots[-1].get("isin") or "",
                "short_name": make_short_name(full_name),
                "full_name": full_name,
                "category": category,
                "monthly_sip_inr": sip_est,
                "sip_day": sip_day,
                "active": True,
                "status": "active",
                "target_corpus_pct": wt,
                "tri_proxy": tri_proxy,
            }
        )

    # Normalize target_corpus_pct to exact 100.0%
    if suggested_funds:
        diff = round(100.0 - sum(f["target_corpus_pct"] for f in suggested_funds), 1)
        suggested_funds[0]["target_corpus_pct"] = round(suggested_funds[0]["target_corpus_pct"] + diff, 1)

    resolved_lots = [lot for lot in lots if lot.get("scheme_code")]
    return {
        **parsed_result,
        "lots": resolved_lots,
        "lot_count": len(resolved_lots),
        "suggested_funds": suggested_funds,
        "unresolved_schemes": sorted(unresolved),
    }
