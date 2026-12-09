# Data Contract (`data/v1/*.json`)

All artifacts under `data/v1/` are strictly RFC-8259 compliant (`allow_nan=False`, finite floats or `null`), atomically written via `.tmp` + `os.replace`, and validated against Draft 2020-12 JSON Schemas in `schemas/`.

| Artifact | Cadence | Purpose | Budget |
| :--- | :--- | :--- | :--- |
| `daily_pulse.json` | Daily (7:07 AM IST) | Common-date fund valuations, SIP ledger lots, TRI spread, VIX regime, Calm signals | Part of `<= 250 KB` gzipped initial load |
| `weekly_deepdive.json` | Weekly (Sunday 7:07 PM IST) | Structural drift, 11 econometric/risk metrics, bootstrap cone, peer comparison | Part of `<= 250 KB` gzipped initial load |
| `news.json` | Daily / Weekly | Balanced sanitized RSS items (`nh3` stripped, HTTPS-only, clickbait rejected) | Part of `<= 250 KB` gzipped initial load |
| `explanations.json` | Daily / Weekly | Pre-baked `Advisor Lens` essays (grounded NVIDIA NIM or deterministic fallback) | Part of `<= 250 KB` gzipped initial load |
| `health.json` | Every Run | Provider status (`amfi`, `yfinance`, `rss` incl. `categories_expected`/`categories_missing`/`category_counts`, `nvidia_nim`), `qual_meta` age alert (`>100d`), byte budgets | Part of `<= 250 KB` gzipped initial load |
| `history_series.json` | Daily | 5-year indexed fund/portfolio/Nifty TRI/VIX series + interactive click pins | Lazy-loaded (`<= 1.5 MB` raw) |

## Config Ledger Contract (`config/ledger_seed.json`)
- Validated against `schemas/ledger_seed.schema.json` (`additionalProperties: false` to block PII keys such as `order_id`, `folio_no`, or email addresses) and enforced for per-holding `tx_id` uniqueness in `src/calm_signal/ledger/sip_ledger.py`.
- Lot `tx_id` formats: legacy `<scheme_code>:<YYYY-MM>:(sip|init)` and collision-free `<scheme_code>:<YYYY-MM-DD>:tx:<sha256_8>[-seq]` (derived strictly from `(scheme_code, date, net_inr, nav, units)`).
