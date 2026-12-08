# Architecture Decisions

1. **Zero-Build Static Architecture (`web/` + `Chart.js`):** Selected vendored local `Chart.js` Canvas + pure ES6+ modules with zero Webpack/Vite/Node runtime steps and strict Content Security Policy (`script-src 'self'`).
2. **Inline Workflow Deployment (`workflow_call`):** Both `daily.yml` and `weekly.yml` invoke `.github/workflows/deploy-pages.yml` directly because commits created with default `GITHUB_TOKEN` do not trigger secondary `push` workflows.
3. **Public Safety & Existing-Portfolio Scope:** Email CAS parsing, screenshot OCR, `order_id`s, and unowned new-fund advice remain strictly excluded from this repository.
4. **Statistical Discipline:** Regression t-statistics use Newey–West HAC covariance; 36-month corpus cones preserve multi-month volatility clustering via `L = 6` Moving Block Bootstrap (`seed = 42`); all undefined denominators map explicitly to `null` + reason string.
