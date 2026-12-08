# UI Design Handoff & Context Brief — DhyaanDo Paisa (`dhyaando-paisa`)

> **How to use this document:** Copy or attach this entire brief directly to a UI/UX-specialist AI (e.g., Stitch, v0, Claude, Gemini, Figma AI). It contains the full product philosophy, visual moodboard, responsive layout blueprint, technical security constraints, exact interactive DOM hooks, and every live JSON field already served by the backend pipeline.

---

## 1. Product Identity & Purpose
**Project Name:** **DhyaanDo Paisa** (`dhyaando-paisa`)  
**Tagline:** *A quiet web companion for a 2–3 year Indian Mutual Fund SIP.*  
**Compliance Banner (Mandatory):** *"Educational & Engineering Project — Not SEBI-Registered Investment Advice. Tracks existing holdings and broad benchmarks only."*

### Problem Being Solved
Broker apps train SIP investors to panic over red/green daily tickers, while spreadsheet quant audits bury answers inside dense 40-column tables. This dashboard creates two calm cadences:
1. **Daily Pulse (30-second morning sanity check):** Did anything meaningful change? Did it come from broad market beta (`Nifty 50 TRI` / `India VIX`) or an individual fund? Does a ₹2,000/month 5th-of-month SIP toward a 36-month ₹1,36,000 target require any action? *(Almost always: no.)*
2. **Weekly Deep-Dive (Sunday statistical review):** Rolling 2Y/3Y SIP stress distribution, 36-month Moving Block Bootstrap goal cone, Newey–West HAC Alpha, Probabilistic Sharpe Ratio (PSR), 95% Monthly CVaR, Ulcer Index, CUSUM drift monitor, 5x5 Down-Market Crisis Correlation Heatmap, RBSA style drift, and structural guardrails (`Small Cap + ESG <= 30%`, Financials overlap `30.49% > 25%`, frozen Tata Small Cap tracker).

### Portfolio Holdings Tracked (5 Funds)
| Scheme Code | Short Name | Category | Monthly SIP (5th) | Status |
| :--- | :--- | :--- | :--- | :--- |
| `120586` | ICICI Large Cap | Large Cap | ₹1,000 | Active (`50%` target) |
| `118989` | HDFC Mid Cap | Mid Cap | ₹400 | Active (`20%` target) |
| `147946` | Bandhan Small Cap | Small Cap | ₹300 | Active (`15%` target) |
| `148516` | ICICI ESG | Thematic ESG | ₹300 | Active (`15%` target) |
| `145206` | Tata Small Cap | Small Cap | ₹0 | **Frozen** (monitor recovery only) |

---

## 2. Visual Aesthetic & Typography Direction
- **Vibe:** Warm, low-arousal **"Editorial Paper & Ink"** (think Financial Times weekend essay + serene data journalism, **NOT** a neon dark-mode crypto terminal or brokerage order screen).
- **Color Tokens:**
  - Canvas background: `#F9F7F2` (warm unbleached paper)
  - Card surface: `#FFFFFF` with crisp `1px solid #E3DED4` borders and subtle stone `#F2EFE9` insets
  - Primary Ink: `#1D232A` · Muted Slate: `#5A6470`
  - Steady / Positive Accent (Sage): `#1E6B52` (soft tint `#E7F3EE`)
  - Watch / Cautionary Accent (Warm Amber): `#B4690E` (soft tint `#FDF3E3`)
  - Structural Alert / Deep Drawdown (Muted Terracotta): `#B83B3B` (soft tint `#FBEAEA`)
  - Interactive / Primary Focus (Editorial Slate Blue): `#2C4A6E`
- **Typography:**
  - Display / Card Headings: Warm serif (`Georgia` / editorial serif stack)
  - UI & Body Copy: Clean system sans with `font-variant-numeric: tabular-nums` enforced on all ₹ amounts, percentages, NAVs, and statistical tables.

---

## 3. Core Architecture & Hard Technical Constraints
Any generated UI code **must** drop cleanly into `web/` under strict GitHub Pages static security rules:
1. **Zero-Build Vanilla Stack:** Only static `HTML5`, `CSS3`, and native `ES6+` JavaScript modules (`web/index.html`, `web/css/styles.css`, `web/js/*.js`). **No React/Next.js/Vite/Tailwind CLI/npm build steps.**
2. **Strict CSP (`script-src 'self'; style-src 'self'; connect-src 'self'`):**
   - **No inline `<script>` or inline `<style>` attributes**, and **no external CDN scripts/fonts** at runtime.
   - Charting uses the locally vendored Canvas library `<script src="vendor/chart.umd.min.js"></script>` (`Chart.js v4.4.7` UMD).
   - Keep the 5x5 Crisis Correlation Matrix as a lightweight styled HTML/CSS table/grid (no D3/Plotly/ECharts bloat).
3. **XSS & Link Security:**
   - Never pass JSON strings from `news.json` or `explanations.json` into `.innerHTML`. Always assign via `.textContent`.
   - External news links must verify `https://` and open with `target="_blank" rel="noopener noreferrer"`.
4. **Static Path Fallback:** Fetch `data/v1/<file>.json` first, falling back to `../data/v1/<file>.json` so both GitHub Pages root (`_site/`) and direct `web/` static previews work identically.
5. **No Chatbot Input:** Replace text chat completely with **Click-to-Explain**: every KPI card, signal chip, fund row, chart pin, chart date, and statistical metric opens pre-baked context in `< 100ms`.

---

## 4. Layout Blueprint & Key UX Upgrade Goals
```text
+-----------------------------------------------------------------------------------+
| Compliance Banner: "Educational & Engineering Project — Not SEBI Advice" | Meta   |
+-----------------------------------------------------------------------------------+
| DhyaanDo Paisa | AMFI Date: YYYY-MM-DD | [Daily Pulse | Weekly] [Simple | Quant]  |
|                |                       |                        [● Health Status] |
+--------------------------------------------------------+--------------------------+
| MAIN CANVAS (Scrollable Left Column)                   | STICKY ADVISOR LENS RAIL |
|                                                        | (~380px desktop sticky;  |
| [Hero Strip: Value | Gain | 1D vs TRI | XIRR | Goal %  |  bottom sheet < 980px)   |
|  + India VIX Regime Pill]                              |                          |
|                                                        | Eyebrow + Title          |
| [Calm Signal Chips: Calm / Watch / Review]             | [Mode + Word Count Tags] |
|                                                        |                          |
| [Main Interactive Chart.js Canvas]                     | Grounded 150-230w Essay  |
|  - Toggle/Overlay: Trajectory (6M/1Y/3Y/5Y)            | in connected paragraphs  |
|    & Underwater Drawdown Curve                         | (Quant summary strip     |
|  - Subtle shaded India VIX Regime Bands (<15, 15-22)   |  shown in Quant Mode)    |
|  - Clickable Event Pins + Click ANY date for readout   |                          |
|                                                        | Grounded Citations Strip |
| [Held Funds Table (click row -> exp_fund_<code>)]      |                          |
|  - Columns adapt smoothly between Simple vs Quant Mode | [Close / Esc support]    |
|                                                        |                          |
| [Balanced News: All | RBI/SEBI | India MF | India & World | Macro | Tech & Auto] |                          |
+--------------------------------------------------------+--------------------------+
```

### Specific UX Polish Requested Over Initial MVP
1. **Visual India VIX Regime Bands:** Render subtle horizontal/background shading or a secondary regime strip showing India VIX zones (`< 15` calm, `15–22` elevated, `> 22` fear) paired with a toggleable **Underwater Drawdown (`drawdown_pct`)** view on the trajectory chart.
2. **Goal Progress & Bootstrap Cone Clarity:** Show a tactile visual meter for ₹31,630 toward the ₹1,36,000 36-month target alongside clean fan/percentile visualization (`P10`..`P90`) vs. target.
3. **Active Selection State:** Visually highlight whichever KPI card, fund row, or signal chip is currently loaded in the **Advisor Lens** drawer so the user never loses visual anchor.
4. **Crisp Simple vs. Quant Progressive Disclosure:** Make `Simple Mode` clean, warm, and jargon-free (focusing on role, ₹ SIP, ₹ value, plain-English risk mood), while `Quant Mode` reveals exact econometric precision (`HAC t-stat`, `PSR %`, `95% CVaR`, `Omega`, `1Y Alpha vs TRI`, `CUSUM S+/S-`, `RBSA weights`).
5. **Graceful `null` Handling:** Short-history (`< 36m`) or zero-variance metrics come through as JSON `null` with `reason` strings — render `"—"` / `"N/A"` gracefully with the `reason` tooltip.

---

## 5. Exact Live JSON Contracts (`data/v1/*.json`)

### A. Initial Bundle (`<= 250 KB` gzipped total — load in parallel at startup)

#### 1) `daily_pulse.json`
```json
{
  "schema_version": "1.0",
  "generated_at_utc": "2026-12-08T05:05:53Z",
  "common_amfi_date": "2026-12-07",
  "portfolio": {
    "invested": 29798.7,
    "current": 31630.3,
    "prev_value": 31454.37,
    "pnl": 1831.6,
    "pnl_pct": 6.15,
    "day_inr": 175.93,
    "day_pct": 0.56,
    "xirr_pct": 7.65,
    "monthly_sip_total_inr": 2000.0,
    "target_corpus_inr": 136000.0,
    "progress_pct": 23.26
  },
  "funds": {
    "120586": {
      "scheme_code": "120586",
      "short_name": "ICICI Large Cap",
      "full_name": "ICICI Prudential Large Cap Fund Direct Growth",
      "category": "Large Cap",
      "status": "active",
      "active": true,
      "monthly_sip_inr": 1000.0,
      "target_corpus_pct": 50.0,
      "units": 135.992,
      "latest_nav": 126.68,
      "invested": 16199.07,
      "current": 17227.47,
      "pnl": 1028.4,
      "pnl_pct": 6.35,
      "day_inr": 87.04,
      "day_pct": 0.51,
      "weight_pct": 54.47,
      "tenure_days": 668,
      "xirr_pct": 7.39,
      "xirr_suppressed": false,
      "drawdown_52w_pct": -1.34,
      "drawdown_full_curr_pct": -1.34,
      "max_dd_full_pct": -37.3,
      "tri_proxy": "147666",
      "ret_1y_pct": -0.91,
      "tri_1y_pct": 1.13,
      "alpha_1y_pct": -2.04
    }
  },
  "benchmarks": {
    "nifty50_tri": {
      "scheme_code": "120716",
      "name": "UTI Nifty 50 Index Direct Growth [TRI Proxy]",
      "as_of_date": "2026-12-07",
      "day_pct": 0.86,
      "portfolio_same_date_day_pct": 0.56,
      "alpha_1d_pct": -0.30,
      "ret_1y_pct": 1.1
    }
  },
  "live_regime": {
    "clock_note": "Yahoo Finance closing/intraday reference; never subtracted from AMFI EOD NAVs.",
    "nifty50_yf": { "ticker": "^NSEI", "as_of_date": "2026-12-08", "close": 26100.0, "day_pct": 0.2 },
    "india_vix_yf": { "ticker": "^INDIAVIX", "as_of_date": "2026-12-08", "close": 14.38, "day_pct": -3.1 },
    "vix_regime": "calm"
  },
  "recent_sip_lots": [
    { "scheme_code": "120586", "short_name": "ICICI Large Cap", "date": "2026-12-07", "net_inr": 999.95, "nav": 125.64, "units": 7.9588, "provenance": "auto_sip_est" }
  ],
  "signals": [
    { "id": "sig_daily_calm", "severity": "calm", "title": "Daily session within normal range (+0.56%)", "metric_key": "portfolio.day_pct", "explanation_id": "exp_daily_move" }
  ]
}
```

#### 2) `weekly_deepdive.json`
Top-level keys:
- `structural`:
  - `allocation_drift`: array of `{ scheme_code, short_name, actual_weight_pct, target_weight_pct, drift_pct }`
  - `smallcap_esg_weight_pct`, `smallcap_esg_cap_pct` (`30.0`), `smallcap_esg_within_cap` (`bool`)
  - `tata_small_cap_recovery`: `{ scheme_code, status: "frozen", invested, current, pnl_pct, drawdown_from_peak_pct, recovery_gap_to_cost_inr }`
  - `qualitative_flags`: array of `{ scope, factor, severity: "calm"|"watch"|"review", detail }` (AUM bloat, tenure `< 5Y`, Financials concentration `30.49% > 25%`, TER drag)
- `statistical_suite`:
  - `twr_ann_pct`, `xirr_pct`, `twr_xirr_divergence_pct`
  - `goal_cone`: `{ target_corpus_inr, horizon_months, current_corpus_inr, monthly_sip_inr, deterministic: { p25_rate_pct, median_rate_pct, p75_rate_pct, p25_corpus_inr, median_corpus_inr, p75_corpus_inr }, bootstrap: { horizon_months, block_length, n_boot, seed, p10_inr, p25_inr, median_inr, p75_inr, p90_inr, reason } }`
  - `jensen_alpha_hac`: `{ months, alpha_ann_pct, beta, t_stat_hac, p_value_hac, r_squared, significant_5pct, reason }`
  - `psr_ir`: `{ months, sharpe_ann, psr_pct, information_ratio, tracking_error_pct, reason }`
  - `timing`: `{ months, tm_gamma, tm_p_value, hm_gamma, hm_p_value, reason }`
  - `tail_drawdown`: `{ ulcer_index, calmar_3y, calmar_note, cvar_95_monthly_pct, omega_ratio, max_dd_pct, recovery_days, reason }`
  - `cusum`: `{ months, s_pos, s_neg, k_sigma, h_sigma, alert, direction, reason }`
  - `diversification_and_crisis`: `{ months_cov, diversification_ratio, portfolio_ann_vol_pct, risk_contributions: [{ scheme_code, short_name, weight_pct, ann_vol_pct, mcr_ann_pct, ccr_pct }], crisis_correlation: { codes, labels, matrix: number[][], down_months }, reason }`
  - `rbsa_style_drift`: `{ recent_18m: { months, weights_pct, r_squared } | null, prior_18m, drift_detected, reason }`
- `funds_quant`: keyed by scheme code (`120586`..`145206`), containing `cagr_3y_pct`, `cagr_5y_pct`, `jensen_alpha_hac`, `psr_ir`, `timing`, `tail_drawdown`, `cusum`, `rolling_2y_sip`, `rolling_3y_sip` (`{ window_count, worst_pct, p25_pct, median_pct, p75_pct, best_pct, pct_windows_negative, pct_beat_benchmark }`).
- `peer_rankings`: `{ small_cap: [...], esg_ethical: [...] }` with `{ code, name, is_held, aum_cr, ter_pct, tenure_yrs, cagr_3y_pct, cagr_5y_pct, ethical_screen }`.
- `methodology_notes`: `{ rolling_overlap_disclosure, horizon_warning, educational_disclaimer }`.

#### 3) `explanations.json`
```json
{
  "schema_version": "1.0",
  "generated_at_utc": "2026-12-08T05:06:10Z",
  "synthesis_mode": "nim_grounded | deterministic_fallback | hybrid",
  "entries": {
    "exp_daily_move": {
      "id": "exp_daily_move",
      "title": "Why Today's Portfolio Moved",
      "simple_essay": "150-230w connected essay separated by \\n\\n...",
      "quant_summary": "AMFI NAV date ... single-line metric citation.",
      "citations": ["AMFI Common Date: 2026-12-07", "UTI Nifty 50 TRI Proxy (120716)"],
      "grounding_passed": true,
      "word_count": 182,
      "source_mode": "nim_grounded | deterministic_fallback"
    }
  }
}
```
Available `explanation_id` keys: `exp_daily_move`, `exp_drawdown_regime`, `exp_goal_cone`, `exp_jensen_alpha`, `exp_diversification`, `exp_tata_recovery`, `exp_cusum`, `exp_psr_ir`, and per-fund `exp_fund_120586`, `exp_fund_118989`, `exp_fund_147946`, `exp_fund_148516`, `exp_fund_145206`.

#### 4) `news.json`
`category_counts`: `{ official_regulatory, indian_business_mf, india_world_news, global_macro, tech_auto_innovation }` · `items`: `[{ id, category, source, title, summary, url, published_utc }]` (`url` always `https://...`, plain text only; covers RBI, SEBI, ET, LiveMint, BS, BusinessLine, Moneycontrol MF, The Hindu, The Wire, BBC, Al Jazeera, Fed, CNBC, TechCrunch, The Verge, MIT Technology Review, Ars Technica, and Motor1).

#### 5) `health.json`
`overall_status`: `"healthy" | "degraded"` · `providers`: `{ amfi, yfinance, rss, nvidia_nim }` · `qual_meta_freshness`: `{ metadata_updated_at, age_days, stale_threshold_days: 100, is_stale }` · `bundle_metrics`: `{ initial_bundle_gzip_kb, initial_budget_gzip_kb: 250.0, within_initial_budget, history_raw_kb, within_history_budget }`.

### B. Lazy-Loaded Chart Artifact (Load asynchronously after initial paint)
#### 6) `history_series.json` (`<= 1.5 MB` raw, 5 years of daily points)
- `dates`: `string[]` (`YYYY-MM-DD`, ~1,240 trading days)
- `portfolio_indexed`: `number[]` (rebased 100 at 5Y start — frontend should dynamically rebase to `100` whenever user clicks `6M` / `1Y` / `3Y` / `5Y`)
- `nifty50_tri_indexed`: `(number | null)[]`
- `india_vix`: `(number | null)[]`
- `drawdown_pct`: `(number | null)[]`
- `fund_series_indexed`: `{ "120586": number[], ... }`
- `event_pins`: `[{ date, label, explanation_id, kind }]`

---

## 6. Deliverable Requested From UI AI
Ask the UI AI to output drop-in replacement files for:
1. `web/index.html` (strict CSP, semantic landmarks, `<script src="vendor/chart.umd.min.js">`, `<script type="module" src="js/app.js">`)
2. `web/css/styles.css` (Editorial Paper & Ink tokens, responsive desktop sticky rail + mobile bottom sheet, accessible focus rings, tabular numbers, crisis heatmap coloring)
3. `web/js/` modules keeping clean client-side XSS safety (`textContent` only), `Chart.js` visualizations (Trajectory + VIX regime band + toggleable Underwater Drawdown + 36M Goal Cone), and local date-click inspection on `history_series.json`.
