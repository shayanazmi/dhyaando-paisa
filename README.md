# DhyaanDo Paisa

**Educational & Engineering Project — Not SEBI-Registered Investment Advice.**

DhyaanDo Paisa is a zero-server, public-safe mutual fund SIP monitoring dashboard built strictly for GitHub Free (**GitHub Actions** + **GitHub Pages**). It computes daily AMFI EOD valuations, weekly econometric risk metrics (Jensen's Alpha with Newey–West HAC, Probabilistic Sharpe Ratio, Ulcer Index, 95% CVaR, Diversification Ratio, RBSA style drift, CUSUM regime checks, and 6-month Moving Block Bootstrap goal cones), balanced sanitized RSS news, and click-to-explain **Advisor Lens** essays without exposing any browser API keys or personal PII.

## Architecture Overview
- **Zero Server / Zero Runtime Keys:** All AMFI, Yahoo Finance, RSS, and optional `NVIDIA_API_KEY` (`nvidia/nemotron-3.5-lightning-30b-a3b` via NVIDIA NIM) synthesis execute inside scheduled GitHub Actions workflows.
- **Strict Dual-Clock Alignment:** AMFI mutual fund EOD valuations align to the common latest fund NAV date (`common_amfi_date`); intraday/T+1 Yahoo Finance (`^INDIAVIX`, `^NSEI`) is isolated strictly as regime context.
- **Initial Payload Budget:** Initial dashboard JSON bundle (`daily_pulse.json`, `weekly_deepdive.json`, `news.json`, `explanations.json`, `health.json`) stays well under `250 KB` gzipped; 5-year chart history (`history_series.json`) loads lazily (`<= 1.5 MB` raw).
- **Zero PII Guarantee:** No Gmail sync, no CAS PDFs, no screenshots, no folio numbers, no `order_id`s.

## Local Setup & Commands
```bash
uv venv --python 3.13 .venv
source .venv/bin/activate
uv pip install -r requirements.txt

# Run tests and linter
ruff check src tests
pytest -v

# Run full pipeline locally
PYTHONPATH=src python -m calm_signal.cli --mode all

# Preview web UI cleanly (mimicking GitHub Pages artifact layout)
rm -rf _site && mkdir -p _site/data && cp -r web/* _site/ && cp -r data/v1 _site/data/v1
python3 -m http.server 8080 --directory _site
```

## GitHub & Live Dashboard
- **Repository:** https://github.com/shayanazmi/dhyaando-paisa
- **GitHub Pages:** https://shayanazmi.github.io/dhyaando-paisa/

## Documentation
- [Data Contract](docs/DATA_CONTRACT.md)
- [Operational Runbook](docs/RUNBOOK.md)
- [Architecture Decisions](docs/DECISIONS.md)
