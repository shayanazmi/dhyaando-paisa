"""Tests for multi-user crypto, generalized Gmail/CAS importers, and rate limiting."""

from __future__ import annotations

import time

import pytest

from calm_signal.providers.cas_import import WrongCasPasswordError, parse_broker_csv_text, parse_cas_pdf_bytes
from calm_signal.providers.gmail_sync import (
    build_scheme_matchers,
    merge_events_into_ledger,
    parse_allotment_email_text,
)
from calm_signal.web_api.crypto import (
    decrypt_secret,
    encrypt_secret,
    generate_pkce_pair,
    sign_token,
    verify_token,
)
from calm_signal.web_api.db import check_rate_limit


def test_aes_gcm_and_session_tokens() -> None:
    ct = encrypt_secret("my-refresh-token", key_secret="super-secret-key-123")
    assert ct.startswith("v1:")
    assert decrypt_secret(ct, key_secret="super-secret-key-123") == "my-refresh-token"
    with pytest.raises(Exception):
        decrypt_secret(ct, key_secret="wrong-key")

    tok = sign_token({"sub": "usr_123", "email": "a@example.com"}, ttl_sec=60, secret="sess-sec")
    verified = verify_token(tok, secret="sess-sec")
    assert verified is not None and verified["sub"] == "usr_123"
    assert verify_token(tok, secret="bad-sec") is None

    expired = sign_token({"sub": "usr_123"}, ttl_sec=-1, secret="sess-sec")
    time.sleep(0.01)
    assert verify_token(expired, secret="sess-sec") is None

    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 32 and len(challenge) >= 32 and verifier != challenge


def test_generalized_gmail_sync_and_idempotent_merge() -> None:
    cfg = {
        "funds": [
            {
                "scheme_code": "999001",
                "short_name": "Custom Flexi",
                "full_name": "Custom Flexi Cap Direct Growth",
                "isin": "INF999K01AB2",
                "email_aliases": ["custom flexi cap"],
            }
        ]
    }
    isin_map, aliases = build_scheme_matchers(cfg)
    assert isin_map["INF999K01AB2"] == "999001"

    cdsl_body = "Dear Investor, INF999K01AB2 12.3456 Credit 05/12/2026 in your demat."
    evs = parse_allotment_email_text(cdsl_body, "2026-12-06", isin_map, aliases)
    assert len(evs) == 1
    assert evs[0]["scheme_code"] == "999001"
    assert evs[0]["units"] == 12.3456
    assert evs[0]["date"] == "2026-12-05"

    ledger = {
        "holdings": {
            "999001": {
                "scheme_code": "999001",
                "lots": [
                    {
                        "tx_id": "999001:2026-12:sip",
                        "date": "2026-12-05",
                        "gross_inr": 1000.0,
                        "net_inr": 999.95,
                        "nav": 81.0,
                        "units": 12.345,
                        "provenance": "auto_sip_est",
                    }
                ],
            }
        }
    }
    merged, added, upgraded = merge_events_into_ledger(ledger, evs, provenance="gmail_verified")
    assert upgraded == 1 and added == 0
    assert merged["holdings"]["999001"]["lots"][0]["provenance"] == "gmail_verified"

    # Re-running with same event must skip idempotently
    merged2, added2, upgraded2 = merge_events_into_ledger(merged, evs, provenance="gmail_verified")
    assert added2 == 0 and upgraded2 == 0 and len(merged2["holdings"]["999001"]["lots"]) == 1


def test_broker_csv_import_and_cas_error_guard() -> None:
    cfg = {
        "funds": [
            {"scheme_code": "120586", "isin": "INF109K016L0", "short_name": "ICICI Large Cap"}
        ]
    }
    csv_text = "date,isin,amount,units,nav\n2026-11-05,INF109K016L0,1000,10.5,95.2381\n2026-11-05,INF000000000,500,5.0,100\n"
    res = parse_broker_csv_text(csv_text, cfg)
    assert res["lot_count"] == 1
    assert res["lots"][0]["scheme_code"] == "120586"
    assert res["unmapped"] == ["INF000000000"]

    with pytest.raises(Exception):
        parse_cas_pdf_bytes(b"not-a-pdf", "pwd", cfg)
    assert issubclass(WrongCasPasswordError, ValueError)


def test_rate_limit_helper() -> None:
    class _FakeDB:
        def __init__(self) -> None:
            self.calls = 0

        def query(self, sql: str, params: list | None = None) -> list[dict]:
            self.calls += 1
            return [{"hits": self.calls}]

    db = _FakeDB()
    assert check_rate_limit(db, "sync:usr1", max_hits=2, window_sec=60) is True
    assert check_rate_limit(db, "sync:usr1", max_hits=2, window_sec=60) is True
    assert check_rate_limit(db, "sync:usr1", max_hits=2, window_sec=60) is False
