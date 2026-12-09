# DhyaanDo Paisa

**Educational & Engineering Project — Not SEBI-Registered Investment Advice.**

DhyaanDo Paisa is a zero-server, public-safe mutual fund SIP monitoring dashboard built strictly for GitHub Free (**GitHub Actions** + **GitHub Pages**). It computes daily AMFI EOD valuations, weekly econometric risk metrics (Jensen's Alpha with Newey–West HAC, Probabilistic Sharpe Ratio, Ulcer Index, 95% CVaR, Diversification Ratio, RBSA style drift, CUSUM regime checks, and 6-month Moving Block Bootstrap goal cones), balanced sanitized RSS news, and click-anywhere **Advisor Lens** explanations without exposing browser API keys or personal PII.

## Architecture & System Boundary

Strict isolation separates private local scripts (`daily_monitor/`) from the public GitHub Actions pipeline and zero-build GitHub Pages frontend:

```mermaid
flowchart LR
    subgraph Local["Local Private Workspace (Mac Only)"]
        DM["daily_monitor/ (Gmail CAS, .env, Folios)"]
        SYNC["sync_dhyaando_ledger.py (Strips PII & Hashes tx_id)"]
        DM --> SYNC
    end

    subgraph Boundary["PUBLIC-SAFE BOUNDARY (Zero PII / Zero Secrets)"]
        SEED["config/ledger_seed.json (Schema-Validated)"]
    end

    subgraph Cloud["GitHub Actions (Python 3.13 CI/CD)"]
        PIPE["Quant Core, Category-Aware nh3 RSS & NVIDIA NIM"]
        GATE["Draft 2020-12 Schemas, allow_nan=False & Static CSP/XSS Gate"]
        PIPE --> GATE
    end

    subgraph Pages["GitHub Pages (Static Read-Only)"]
        UI["Zero-Build ES6+ UI (6 Micro-Graphs + 5 Chart.js Canvases)"]
        LENS["Advisor Lens (Click-Anywhere Point Telemetry + Essays)"]
        UI <--> LENS
    end

    SYNC -. "Optional local push" .-> SEED
    SEED --> PIPE
    GATE -- "workflow_call" --> UI
```

## End-to-End Data Flow

```mermaid
flowchart LR
    E1["AMFI NAVAll & mfapi.in"] --> P1["P1: Header Parser & Dual-Clock Aligner"]
    E2["Yahoo Finance (INDIAVIX, NSEI)"] --> P1
    E3["config/ (portfolio, ledger_seed, qual_meta)"] --> P2["P2: 5th SIP Ledger & Quant Suite"]
    E4["23 Balanced RSS Feeds"] --> P3["P3: Category Health Gate & nh3 Sanitizer"]

    P1 --> D1["D1: health.json"]
    P1 --> P2
    P2 --> D2["D2: daily_pulse, weekly_deepdive, history_series"]
    P3 --> D3["D3: news.json"]

    D2 --> P4["P4: NVIDIA NIM (nemotron-3.5-lightning) & Grounding Gate"]
    D3 --> P4
    P4 --> D4["D4: explanations.json"]

    D1 --> UI["Static ES6+ UI & Data Health Modal"]
    D2 --> UI
    D3 --> UI
    D4 --> UI
```

## Pipeline Resilience & Interactive UI States

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Ingesting : Daily / Weekly Cron
    Ingesting --> DegradedIngest : Upstream 429 or Category Outage
    Ingesting --> Computing : Feeds OK
    DegradedIngest --> Computing : Cached / Surviving Fallback
    Computing --> SynthesizingAI : Metrics Finite
    SynthesizingAI --> TemplateFallback : Key Missing / Grounding Reject
    SynthesizingAI --> ValidatingGate : Grounded OK
    TemplateFallback --> ValidatingGate : Deterministic Essay
    ValidatingGate --> FailedAborted : Schema Error (Keep Prior JSON)
    FailedAborted --> Idle
    ValidatingGate --> DeployedPages : workflow_call deploy-pages.yml
    DeployedPages --> DashboardView : Simple / Quant Mode
    DashboardView --> AdvisorLensOpen : Click Any Bar, Point, Cell, or Row
    AdvisorLensOpen --> DashboardView : Close / Esc
```

## Abstraction Levels

```mermaid
flowchart TB
    L5["Level 5 · Presentation & Interaction: Zero-Build ES6+ UI (Hero, 6 Micro-Graphs, 5 Chart.js Canvases, Advisor Lens)"]
    L4["Level 4 · Versioned Data Contract: RFC-8259 JSON (data/v1/*.json) & Draft 2020-12 Schemas (schemas/*.schema.json)"]
    L3["Level 3 · Domain & Quant Engine: 5th-SIP Ledger, 15+ Econometric Metrics, Bootstrap Cone, NVIDIA NIM Grounder"]
    L2["Level 2 · Ingestion, Alignment & Hygiene: Dual-Clock AMFI/VIX Aligner, Category RSS Health Gate, nh3 Sanitizer"]
    L1["Level 1 · External & Config Primitives: AMFI NAVAll / mfapi.in, Yahoo Finance, 23 RSS Feeds, config/*.json"]
    L0["Isolated Local Bridge (Mac Only): daily_monitor/sync_dhyaando_ledger.py (PII-Stripped tx_id Sync)"]

    L1 --> L2
    L2 --> L3
    L3 --> L4
    L4 --> L5
    L0 -. "Optional PII-free seed update" .-> L1
```

## Key Engineering Guarantees
- **Zero Server / Zero Runtime Keys:** All AMFI, Yahoo Finance, RSS, and optional `NVIDIA_API_KEY` (`nvidia/nemotron-3.5-lightning-30b-a3b` with `enable_thinking: false` via NVIDIA NIM) execute inside scheduled GitHub Actions workflows.
- **Strict Dual-Clock Alignment:** AMFI mutual fund EOD valuations align to the common latest fund NAV date (`common_amfi_date`); intraday/T+1 Yahoo Finance (`^INDIAVIX`, `^NSEI`) is isolated strictly as regime context.
- **Strict CSP & XSS Safety:** `script-src 'self'; style-src 'self'`, zero `.innerHTML`, `nh3` HTML sanitization, and `https:` URL verification enforced by `tests/test_web_static.py`.
- **Payload Budget:** Initial dashboard JSON bundle (`daily_pulse.json`, `weekly_deepdive.json`, `news.json`, `explanations.json`, `health.json`) stays well under `250 KB` gzipped; 5-year chart history (`history_series.json`) loads lazily (`<= 1.5 MB` raw).
- **Zero PII Guarantee:** No Gmail sync, no CAS PDFs, no screenshots, no folio numbers, and no `order_id`s enter the repository (`schemas/ledger_seed.schema.json` enforces `additionalProperties: false`).

## Local Setup & Commands
```bash
uv venv --python 3.13 .venv
source .venv/bin/activate
uv pip install -r requirements.txt

# Run linter and test suite (including schema & static CSP/XSS gates)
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
- [UI Design Handoff](docs/UI_DESIGN_HANDOFF.md)
