"""Increment 3 tests: XSS/HTML sanitization, clickbait filter, grounding verifier, outage recovery."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from calm_signal.cli import run_pipeline
from calm_signal.explainer.advisor import build_explanations, verify_explanation_grounding
from calm_signal.sentiment.rss_fetcher import fetch_balanced_news, is_valid_https_url, sanitize_plain_text
from calm_signal.validators.json_io import atomic_write_json


class _FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        return None


class _FakeSession:
    def __init__(self, xml_bytes: bytes) -> None:
        self._xml = xml_bytes

    def get(self, *args, **kwargs) -> _FakeResponse:
        return _FakeResponse(self._xml)


def test_xss_sanitization_and_clickbait_rejection() -> None:
    """HTML script payloads and javascript:/http:// URLs are strictly neutralized or rejected."""
    dirty = '<script>alert("xss")</script><b>RBI holds repo rate</b> <img src=x onerror=alert(1)>'
    clean = sanitize_plain_text(dirty)
    assert "<script" not in clean.lower()
    assert "onerror" not in clean.lower()
    assert "RBI holds repo rate" in clean

    assert is_valid_https_url("https://www.rbi.org.in/press.xml") is True
    assert is_valid_https_url("http://insecure.example.com/feed") is False
    assert is_valid_https_url("javascript:alert(1)") is False

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0"><channel><title>Test</title>
      <item>
        <title><![CDATA[<script>steal()</script>RBI Liquidity Policy Update & Mutual Fund Flows]]></title>
        <link>https://www.rbi.org.in/update-1</link>
        <description><![CDATA[<b>Repo rate</b> unchanged in policy review.]]></description>
      </item>
      <item>
        <title>10 Multibagger Rocket Stocks to Buy Now!</title>
        <link>https://www.example.com/clickbait</link>
        <description>Guaranteed return hype.</description>
      </item>
      <item>
        <title>Bad Scheme Link</title>
        <link>javascript:alert(9)</link>
        <description>Should be dropped.</description>
      </item>
    </channel></rss>"""

    feeds_cfg = {
        "max_items_total": 10,
        "category_caps": {"official_regulatory": 3},
        "relevance_keywords": ["rbi", "mutual fund"],
        "feeds": [{"id": "rbi", "name": "RBI", "category": "official_regulatory", "url": "https://www.rbi.org.in/rss.xml"}],
    }
    payload, _ = fetch_balanced_news(feeds_cfg, session=_FakeSession(rss_xml))
    assert len(payload["items"]) == 1
    assert payload["items"][0]["title"] == "RBI Liquidity Policy Update & Mutual Fund Flows"
    assert "<script" not in payload["items"][0]["summary"]


def test_round_robin_category_fairness_and_word_boundaries(tmp_path: Path) -> None:
    """Round-robin prevents fast feeds from crowding peers, and word-boundary matching avoids substring false hits."""
    xml_by_url = {
        "https://a.example.com/rss": b"""<rss version="2.0"><channel>
          <item><title>AI chip demand surges at TSMC</title><link>https://a.example.com/1</link><description>Semiconductor orders jump.</description></item>
          <item><title>New EV battery plant opens</title><link>https://a.example.com/2</link><description>Electric SUV launch.</description></item>
          <item><title>Best Deals promo code on cables</title><link>https://a.example.com/3</link><description>AI gadget discount.</description></item>
        </channel></rss>""",
        "https://b.example.com/rss": b"""<rss version="2.0"><channel>
          <item><title>He said every gadget works</title><link>https://b.example.com/1</link><description>Unrelated lifestyle commentary here.</description></item>
          <item><title>Motor1 tests hybrid flagship</title><link>https://b.example.com/2</link><description>Hybrid powertrain review.</description></item>
        </channel></rss>""",
    }

    class _UrlSession:
        def get(self, url, *args, **kwargs):
            return _FakeResponse(xml_by_url[url])

    feeds_cfg = {
        "max_items_total": 10,
        "max_per_feed": 2,
        "category_caps": {"tech_auto_innovation": 3},
        "category_keywords": {"tech_auto_innovation": ["ai", "ev", "hybrid"]},
        "feeds": [
            {"id": "fa", "name": "TechA", "category": "tech_auto_innovation", "url": "https://a.example.com/rss"},
            {"id": "fb", "name": "Motor1", "category": "tech_auto_innovation", "url": "https://b.example.com/rss"},
        ],
    }
    payload, _ = fetch_balanced_news(feeds_cfg, session=_UrlSession())
    titles = [x["title"] for x in payload["items"]]
    assert "Best Deals promo code on cables" not in titles
    assert "He said every gadget works" not in titles
    assert "Motor1 tests hybrid flagship" in titles
    assert len(payload["items"]) == 3
    atomic_write_json(payload, tmp_path / "news.json", "news.schema.json")


def test_nim_grounding_verifier_and_mock_api(monkeypatch) -> None:
    """Grounding checker rejects hallucinated figures and NVIDIA NIM OpenAI-compatible client routes cleanly."""
    facts = json.dumps({"day_pct": -0.45, "current": 29500, "vix": 14.2})
    filler_words = " ".join(["market"] * 85)
    good = (
        f"Your portfolio moved -0.45% today to 29500 as India VIX stood near 14.2. {filler_words}"
    )
    assert verify_explanation_grounding(good, facts) is True

    hallucinated = (
        f"Your portfolio jumped 88.75% today to 29500 as India VIX stood near 14.2. {filler_words}"
    )
    assert verify_explanation_grounding(hallucinated, facts) is False

    fluff = f"Furthermore, your portfolio moved -0.45% today to 29500. {filler_words}"
    assert verify_explanation_grounding(fluff, facts) is False

    # Verify NVIDIA NIM integration path with realistic portfolio fixture & mocked HTTPS endpoint
    sample_daily = {
        "common_amfi_date": "2026-12-07",
        "portfolio": {"current": 31630.3, "invested": 29798.7, "day_inr": 120.0, "day_pct": 0.38, "monthly_sip_total_inr": 2000.0, "target_corpus_inr": 136000.0},
        "benchmarks": {"nifty50_tri": {"day_pct": 0.25, "alpha_1d_pct": 0.13}},
        "live_regime": {"india_vix_yf": {"close": 14.15}, "vix_regime": "calm"},
        "funds": {},
    }

    class _NimResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            essay = " ".join(["equity"] * 90) + " Your portfolio moved 0.38% today to 31630.3 with VIX at 14.15."
            return {"choices": [{"message": {"content": essay}}]}

    monkeypatch.setenv("NVIDIA_API_KEY", "mock-nim-api-key")
    with patch("calm_signal.explainer.advisor.requests.post", return_value=_NimResp()) as mock_post:
        exp, status = build_explanations(sample_daily, None, {"items": []}, mode="daily")
    assert mock_post.called
    assert status["provider"] == "nvidia_nim"
    assert status["nim_grounded_count"] == 1
    assert status["fallback_count"] == 1
    assert exp["synthesis_mode"] == "hybrid"
    assert exp["entries"]["exp_daily_move"]["source_mode"] == "nim_grounded"
    assert exp["entries"]["exp_drawdown_regime"]["source_mode"] == "deterministic_fallback"


def test_outage_preserves_prior_daily_pulse(tmp_path: Path) -> None:
    """When AMFI fails completely, prior valid daily_pulse.json stays intact and health marks failed."""
    out_dir = tmp_path / "v1"
    prior_daily = {
        "schema_version": "1.0",
        "generated_at_utc": "2026-12-07T01:37:00Z",
        "common_amfi_date": "2026-12-06",
        "portfolio": {
            "invested": 27000,
            "current": 29000,
            "pnl": 2000,
            "pnl_pct": 7.41,
            "day_inr": 100,
            "day_pct": 0.35,
            "xirr_pct": 7.5,
            "monthly_sip_total_inr": 2000,
        },
        "funds": {},
        "benchmarks": {},
        "live_regime": {},
        "signals": [{"id": "s1", "severity": "calm", "title": "Prior intact", "metric_key": "day_pct", "explanation_id": "exp_daily_move"}],
    }
    atomic_write_json(prior_daily, out_dir / "daily_pulse.json", "daily_pulse.schema.json")

    with (
        patch("calm_signal.cli.fetch_all_amfi_schemes", return_value=({}, {"provider": "amfi", "status": "failed"})),
        patch("calm_signal.cli.fetch_market_regime", return_value=({}, {"provider": "yfinance", "status": "failed"})),
        patch("calm_signal.cli.fetch_balanced_news", return_value=({"schema_version": "1.0", "generated_at_utc": "2026-12-08T00:00:00Z", "category_counts": {}, "items": []}, {"provider": "rss", "status": "failed"})),
    ):
        health = run_pipeline(mode="daily", out_dir=out_dir, cache_dir=tmp_path / "cache")

    assert health["providers"]["amfi"]["status"] == "failed"
    preserved = json.loads((out_dir / "daily_pulse.json").read_text())
    assert preserved["common_amfi_date"] == "2026-12-06"


def test_rss_health_gate_category_outage_vs_redundant_feed(tmp_path: Path) -> None:
    """Simultaneous category failure or HTTP-200 empty category must degrade health; redundant feed failure with full quota stays healthy."""
    import requests as req_lib

    from calm_signal.analytics.daily import build_health_snapshot

    reg_xml = b"""<rss version="2.0"><channel>
      <item><title>RBI Liquidity Note</title><link>https://www.rbi.org.in/1</link><description>Repo unchanged.</description></item>
    </channel></rss>"""
    biz_xml_1 = b"""<rss version="2.0"><channel>
      <item><title>Nifty equity inflows rise</title><link>https://a.example.com/1</link><description>Mutual fund SIP steady.</description></item>
      <item><title>SEBI mutual fund circular</title><link>https://a.example.com/2</link><description>SIP rules updated.</description></item>
    </channel></rss>"""
    biz_xml_2 = b"""<rss version="2.0"><channel>
      <item><title>Sensex earnings rally</title><link>https://b.example.com/1</link><description>Equity market gains.</description></item>
    </channel></rss>"""
    empty_xml = b"""<rss version="2.0"><channel></channel></rss>"""
    filtered_xml = b"""<rss version="2.0"><channel>
      <item><title>10 Multibagger Rocket Stocks to Buy Now!</title><link>https://x.example.com/1</link><description>Hype.</description></item>
      <item><title>Insecure regulatory link</title><link>http://www.rbi.org.in/1</link><description>Non-HTTPS.</description></item>
    </channel></rss>"""

    class _ModeSession:
        def __init__(self, responses: dict[str, bytes | Exception]) -> None:
            self._responses = responses

        def get(self, url: str, *args, **kwargs):
            val = self._responses[url]
            if isinstance(val, Exception):
                raise val
            return _FakeResponse(val)

    feeds_cfg = {
        "max_items_total": 3,
        "max_per_feed": 2,
        "category_caps": {"official_regulatory": 1, "indian_business_mf": 2},
        "relevance_keywords": ["nifty", "mutual fund", "sensex", "equity"],
        "feeds": [
            {"id": "rbi_press", "name": "RBI", "category": "official_regulatory", "url": "https://rbi.example.com/rss"},
            {"id": "sebi_rss", "name": "SEBI", "category": "official_regulatory", "url": "https://sebi.example.com/rss"},
            {"id": "et_markets", "name": "ET", "category": "indian_business_mf", "url": "https://a.example.com/rss"},
            {"id": "bs_markets", "name": "BS", "category": "indian_business_mf", "url": "https://b.example.com/rss"},
            {"id": "mc_mf", "name": "MC", "category": "indian_business_mf", "url": "https://c.example.com/rss"},
        ],
    }

    cfg_overcap = {**feeds_cfg, "max_items_total": 2, "category_caps": {"official_regulatory": 1, "indian_business_mf": 2}}
    _, status_1 = fetch_balanced_news(
        cfg_overcap,
        session=_ModeSession({
            "https://rbi.example.com/rss": req_lib.ConnectTimeout("timeout"),
            "https://sebi.example.com/rss": req_lib.HTTPError("403"),
            "https://a.example.com/rss": biz_xml_1,
            "https://b.example.com/rss": biz_xml_2,
            "https://c.example.com/rss": empty_xml,
        }),
    )
    assert status_1["items_kept"] == 2
    assert status_1["categories_missing"] == ["official_regulatory"]
    assert status_1["status"] == "degraded"

    _, status_2a = fetch_balanced_news(
        cfg_overcap,
        session=_ModeSession({
            "https://rbi.example.com/rss": empty_xml,
            "https://sebi.example.com/rss": empty_xml,
            "https://a.example.com/rss": biz_xml_1,
            "https://b.example.com/rss": biz_xml_2,
            "https://c.example.com/rss": empty_xml,
        }),
    )
    assert set(status_2a["feeds_failed"]) == {"rbi_press", "sebi_rss", "mc_mf"}
    assert status_2a["categories_missing"] == ["official_regulatory"]
    assert status_2a["status"] == "degraded"

    _, status_2b = fetch_balanced_news(
        cfg_overcap,
        session=_ModeSession({
            "https://rbi.example.com/rss": filtered_xml,
            "https://sebi.example.com/rss": filtered_xml,
            "https://a.example.com/rss": biz_xml_1,
            "https://b.example.com/rss": biz_xml_2,
            "https://c.example.com/rss": filtered_xml,
        }),
    )
    assert status_2b["feeds_failed"] == []
    assert status_2b["categories_missing"] == ["official_regulatory"]
    assert status_2b["status"] == "degraded"

    _, status_3 = fetch_balanced_news(
        feeds_cfg,
        session=_ModeSession({
            "https://rbi.example.com/rss": reg_xml,
            "https://sebi.example.com/rss": reg_xml,
            "https://a.example.com/rss": biz_xml_1,
            "https://b.example.com/rss": biz_xml_2,
            "https://c.example.com/rss": req_lib.HTTPError("403"),
        }),
    )
    assert status_3["feeds_failed"] == ["mc_mf"]
    assert status_3["categories_missing"] == []
    assert status_3["items_kept"] == 3
    assert status_3["status"] == "healthy"

    payload_neg, status_neg = fetch_balanced_news(
        {**feeds_cfg, "max_items_total": -1},
        session=_ModeSession({
            "https://rbi.example.com/rss": reg_xml,
            "https://sebi.example.com/rss": reg_xml,
            "https://a.example.com/rss": biz_xml_1,
            "https://b.example.com/rss": biz_xml_2,
            "https://c.example.com/rss": biz_xml_2,
        }),
    )
    assert payload_neg["items"] == []
    assert status_neg["items_kept"] == 0
    assert status_neg["status"] == "failed"

    health = build_health_snapshot(
        {"status": "healthy"}, {"status": "healthy"}, status_1, {"status": "skipped"},
        {"metadata_updated_at": "2026-12-08"}, {"alerts": {"qual_meta_stale_days": 100}}, {},
    )
    assert health["overall_status"] == "degraded"
    atomic_write_json(health, tmp_path / "health.json", "health.schema.json")


def test_navall_1row_newer_date_preserves_prior_daily_pulse(tmp_path: Path) -> None:
    """1-row NAVAll fallback newer than other funds must not crash with IndexError; prior snapshot stays intact."""
    import pandas as pd

    out_dir = tmp_path / "v1"
    prior_daily = {
        "schema_version": "1.0",
        "generated_at_utc": "2026-12-10T01:37:00Z",
        "common_amfi_date": "2026-12-09",
        "portfolio": {
            "invested": 27000,
            "current": 29000,
            "pnl": 2000,
            "pnl_pct": 7.41,
            "day_inr": 100,
            "day_pct": 0.35,
            "xirr_pct": 7.5,
            "monthly_sip_total_inr": 2000,
        },
        "funds": {},
        "benchmarks": {},
        "live_regime": {},
        "signals": [{"id": "s1", "severity": "calm", "title": "Prior intact", "metric_key": "day_pct", "explanation_id": "exp_daily_move"}],
    }
    atomic_write_json(prior_daily, out_dir / "daily_pulse.json", "daily_pulse.schema.json")

    hist_idx = pd.to_datetime(["2026-12-09", "2026-12-10"])
    one_row_idx = pd.to_datetime(["2026-12-11"])
    amfi_map = {
        "120586": pd.Series([100.0, 101.0], index=hist_idx, name="120586"),
        "118989": pd.Series([200.0, 202.0], index=hist_idx, name="118989"),
        "130503": pd.Series([50.0, 50.5], index=hist_idx, name="130503"),
        "148516": pd.Series([25.0], index=one_row_idx, name="148516"),
        "120716": pd.Series([150.0, 151.0], index=hist_idx, name="120716"),
    }

    with (
        patch("calm_signal.cli.fetch_all_amfi_schemes", return_value=(amfi_map, {"provider": "amfi", "status": "degraded"})),
        patch("calm_signal.cli.fetch_market_regime", return_value=({}, {"provider": "yfinance", "status": "failed"})),
        patch("calm_signal.cli.fetch_balanced_news", return_value=({"schema_version": "1.0", "generated_at_utc": "2026-12-11T00:00:00Z", "category_counts": {}, "items": []}, {"provider": "rss", "status": "failed"})),
    ):
        health = run_pipeline(mode="daily", out_dir=out_dir, cache_dir=tmp_path / "cache")

    assert health["providers"]["amfi"]["status"] == "degraded"
    preserved = json.loads((out_dir / "daily_pulse.json").read_text())
    assert preserved["common_amfi_date"] == "2026-12-09"


def test_daily_pulse_empty_slice_guard() -> None:
    """build_daily_pulse must raise ValueError (not IndexError) when a fund has no NAV <= common_amfi_date."""
    import pandas as pd
    import pytest

    from calm_signal.analytics.daily import build_daily_pulse

    ledger = {
        "holdings": {
            "120586": {"lots": [], "short_name": "Fund A"},
            "148516": {"lots": [], "short_name": "Fund B"},
        }
    }
    amfi_map = {
        "120586": pd.Series([100.0, 101.0], index=pd.to_datetime(["2026-12-09", "2026-12-10"])),
        "148516": pd.Series([25.0], index=pd.to_datetime(["2026-12-11"])),
    }
    with pytest.raises(ValueError, match="has no NAV on or before 2026-12-10"):
        build_daily_pulse(ledger, amfi_map, {}, {"funds": []})
