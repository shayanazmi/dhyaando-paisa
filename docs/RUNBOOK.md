# Operational Runbook

## 1. Publishing to GitHub (Manual User Steps)
1. Repository: [`shayanazmi/dhyaando-paisa`](https://github.com/shayanazmi/dhyaando-paisa) (`https://github.com/shayanazmi/dhyaando-paisa.git`).
2. Push this local repository to `main`.
3. Go to **Settings -> Pages -> Build and deployment -> Source** and select **GitHub Actions** (deployed URL: `https://shayanazmi.github.io/dhyaando-paisa/`).
4. Optional: Go to **Settings -> Secrets and variables -> Actions** and add `NVIDIA_API_KEY` (from build.nvidia.com) to enable low-latency grounded narrative synthesis via `nvidia/nemotron-3.5-lightning-30b-a3b`. If omitted, Calm Signal seamlessly uses deterministic grounded essays.
5. Open **Actions -> Weekly Quant Deep-Dive -> Run workflow (`workflow_dispatch`)** for your first live cloud build.

## 2. Outage & Failure Recovery
- **AMFI `api.mfapi.in` timeout:** Automatically falls back to cached CSVs and header-aware parsing of official `NAVAll.txt`. If held NAVs are unavailable cleanly, prior valid `daily_pulse.json` and `weekly_deepdive.json` stay untouched while `health.json` records `degraded`/`failed`.
- **Yahoo Finance HTTP 429:** Degrades cleanly to last cached `^NSEI` and `^INDIAVIX` close without blocking AMFI portfolio calculations.
- **Qualitative Metadata Drift (>100 days):** Update `config/qual_meta.json` (`aum_cr`, `ter_pct`, `tenure_yrs`, `portfolio_overlap_notes`, and `metadata_updated_at`) quarterly. When `age_days > 100`, the dashboard Data Health pill turns amber automatically.
