/**
 * Main Calm Signal application controller: view/mode routing, DOM rendering, and lazy history loading.
 */

import { initAdvisorDrawer, openExplanation, openHistoricalDateInspect } from "./advisorDrawer.js";
import { renderGoalConeChart, renderTrajectoryChart } from "./chartRenderer.js";
import { loadHistorySeries, loadInitialBundle } from "./dataClient.js";
import { initHealthPanel } from "./healthPanel.js";

const state = {
  view: "daily",
  mode: "simple",
  range: "5Y",
  newsCategory: "all",
  bundle: null,
  history: null,
};

function fmtInr(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

function fmtSignedPct(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function renderKpiStrip() {
  const { daily } = state.bundle;
  const p = daily.portfolio;
  const tri = daily.benchmarks?.nifty50_tri || {};
  const vix = daily.live_regime?.india_vix_yf || {};
  const wrap = document.getElementById("kpi-strip");
  wrap.replaceChildren();

  const cards = [
    {
      label: "Portfolio Value",
      val: fmtInr(p.current),
      sub: `Invested ${fmtInr(p.invested)}`,
      exp: "exp_daily_move",
    },
    {
      label: "Total Gain",
      val: `${p.pnl >= 0 ? "+" : ""}${fmtInr(p.pnl)}`,
      sub: `${fmtSignedPct(p.pnl_pct)} cumulative`,
      cls: p.pnl >= 0 ? "pos" : "neg",
      exp: "exp_daily_move",
    },
    {
      label: "1-Day Change",
      val: fmtSignedPct(p.day_pct),
      sub: `vs Nifty TRI ${fmtSignedPct(tri.day_pct)}`,
      cls: p.day_pct >= 0 ? "pos" : "neg",
      exp: "exp_daily_move",
    },
    {
      label: "Portfolio XIRR",
      val: p.xirr_pct != null ? `${p.xirr_pct.toFixed(2)}%` : "—",
      sub: `${fmtInr(p.monthly_sip_total_inr)}/mo SIP`,
      exp: "exp_goal_cone",
    },
    {
      label: "36M Goal Progress",
      val: `${(p.progress_pct || 0).toFixed(1)}%`,
      sub: `Target ${fmtInr(p.target_corpus_inr)}`,
      exp: "exp_goal_cone",
    },
    {
      label: "India VIX Regime",
      val: vix.close != null ? `${vix.close.toFixed(2)}` : "N/A",
      sub: `${daily.live_regime?.vix_regime || "—"} (${vix.as_of_date || "cached"})`,
      exp: "exp_drawdown_regime",
    },
  ];

  for (const c of cards) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "kpi-card";
    btn.addEventListener("click", () => openExplanation(c.exp, state.bundle.explanations, state.mode));

    const l = document.createElement("div");
    l.className = "kpi-label";
    l.textContent = c.label;
    const v = document.createElement("div");
    v.className = `kpi-val ${c.cls || ""}`;
    v.textContent = c.val;
    const s = document.createElement("div");
    s.className = "kpi-sub";
    s.textContent = c.sub;
    btn.append(l, v, s);
    wrap.appendChild(btn);
  }
}

function renderSignals() {
  const { daily, explanations } = state.bundle;
  const wrap = document.getElementById("signals-strip");
  wrap.replaceChildren();
  for (const sig of daily.signals || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `signal-chip ${sig.severity}`;
    btn.textContent = `${sig.severity.toUpperCase()} · ${sig.title}`;
    btn.addEventListener("click", () => openExplanation(sig.explanation_id, explanations, state.mode));
    wrap.appendChild(btn);
  }
}

function renderFundsTable() {
  const { daily, explanations } = state.bundle;
  const thead = document.getElementById("funds-thead");
  const tbody = document.getElementById("funds-tbody");
  thead.replaceChildren();
  tbody.replaceChildren();

  const cols =
    state.mode === "quant"
      ? ["Fund", "Status", "Weight", "NAV", "Value", "1D %", "XIRR", "1Y vs TRI", "Peak DD"]
      : ["Fund", "Category", "Monthly SIP", "Invested", "Value", "Gain %", "1D %"];

  const hr = document.createElement("tr");
  for (const c of cols) {
    const th = document.createElement("th");
    th.textContent = c;
    hr.appendChild(th);
  }
  thead.appendChild(hr);

  for (const [code, f] of Object.entries(daily.funds || {})) {
    const tr = document.createElement("tr");
    tr.addEventListener("click", () => openExplanation(`exp_fund_${code}`, explanations, state.mode));

    const cells =
      state.mode === "quant"
        ? [
            f.short_name,
            f.status,
            `${f.weight_pct.toFixed(1)}%`,
            f.latest_nav.toFixed(2),
            fmtInr(f.current),
            fmtSignedPct(f.day_pct),
            f.xirr_suppressed ? "<180d" : `${f.xirr_pct?.toFixed(2) ?? "—"}%`,
            f.alpha_1y_pct != null ? fmtSignedPct(f.alpha_1y_pct) : "—",
            `${f.drawdown_full_curr_pct.toFixed(2)}%`,
          ]
        : [
            f.short_name,
            f.category,
            f.active ? fmtInr(f.monthly_sip_inr) : "Frozen (₹0)",
            fmtInr(f.invested),
            fmtInr(f.current),
            fmtSignedPct(f.pnl_pct),
            fmtSignedPct(f.day_pct),
          ];

    cells.forEach((val, idx) => {
      const td = document.createElement("td");
      if (state.mode === "quant" && idx === 1) {
        const span = document.createElement("span");
        span.className = `status-tag ${f.status}`;
        span.textContent = f.status;
        td.appendChild(span);
      } else {
        td.textContent = val;
      }
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }
}

const NEWS_CAT_LABELS = {
  official_regulatory: "RBI / SEBI",
  indian_business_mf: "India MF",
  india_world_news: "India & World",
  global_macro: "Global Macro",
  tech_auto_innovation: "Tech & Auto",
};

function renderNews() {
  const { news } = state.bundle;
  const wrap = document.getElementById("news-list");
  wrap.replaceChildren();

  const items = (news.items || []).filter(
    (item) => state.newsCategory === "all" || item.category === state.newsCategory
  );

  if (items.length === 0) {
    const emptyP = document.createElement("p");
    emptyP.className = "muted";
    emptyP.textContent = "No qualifying articles matched this filter in the current snapshot.";
    wrap.appendChild(emptyP);
    return;
  }

  for (const item of items) {
    const card = document.createElement("div");
    card.className = "news-card";

    const meta = document.createElement("div");
    meta.className = "news-meta";
    const srcSpan = document.createElement("span");
    srcSpan.textContent = `${item.source} · ${NEWS_CAT_LABELS[item.category] || item.category}`;
    const dtSpan = document.createElement("span");
    dtSpan.textContent = String(item.published_utc || "").slice(0, 10);
    meta.append(srcSpan, dtSpan);

    const h4 = document.createElement("h4");
    h4.className = "news-title";
    const a = document.createElement("a");
    a.href = item.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = item.title;
    h4.appendChild(a);

    const sum = document.createElement("p");
    sum.className = "news-summary";
    sum.textContent = item.summary;

    card.append(meta, h4, sum);
    wrap.appendChild(card);
  }
}

function renderWeeklyView() {
  const { weekly, explanations } = state.bundle;
  if (!weekly) return;

  const notes = weekly.methodology_notes || {};
  document.getElementById("weekly-methodology-note").textContent =
    `${notes.rolling_overlap_disclosure || ""} ${notes.horizon_warning || ""}`;

  const ss = weekly.statistical_suite || {};
  const cone = ss.goal_cone || {};
  renderGoalConeChart(cone);

  const boot = cone.bootstrap || {};
  const det = cone.deterministic || {};
  const coneStats = document.getElementById("goal-cone-stats");
  coneStats.replaceChildren();
  for (const [k, v] of [
    ["Bootstrap P25", fmtInr(boot.p25_inr)],
    ["Bootstrap Median", fmtInr(boot.median_inr)],
    ["Bootstrap P75", fmtInr(boot.p75_inr)],
    ["Linear Median", fmtInr(det.median_corpus_inr)],
  ]) {
    const d = document.createElement("div");
    d.className = "mini-stat";
    const kEl = document.createElement("div");
    kEl.className = "k";
    kEl.textContent = k;
    const vEl = document.createElement("div");
    vEl.className = "v";
    vEl.textContent = v;
    d.append(kEl, vEl);
    coneStats.appendChild(d);
  }

  // Econometric cards
  const statGrid = document.getElementById("stat-suite-grid");
  statGrid.replaceChildren();
  const alpha = ss.jensen_alpha_hac || {};
  const psr = ss.psr_ir || {};
  const tail = ss.tail_drawdown || {};
  const timing = ss.timing || {};
  const cusum = ss.cusum || {};
  const statItems =
    state.mode === "quant"
      ? [
          ["TWR vs XIRR", `${ss.twr_ann_pct ?? "—"}% / ${ss.xirr_pct ?? "—"}%`],
          ["Jensen Alpha (HAC)", `${alpha.alpha_ann_pct ?? "—"}% (t=${alpha.t_stat_hac ?? "—"})`],
          ["PSR / Info Ratio", `${psr.psr_pct ?? "—"}% / ${psr.information_ratio ?? "—"}`],
          ["TM / HM Gamma", `${timing.tm_gamma ?? "—"} / ${timing.hm_gamma ?? "—"}`],
          ["Ulcer / Calmar 3Y", `${tail.ulcer_index ?? "—"} / ${tail.calmar_3y ?? "—"}`],
          ["95% CVaR / Omega", `${tail.cvar_95_monthly_pct ?? "—"}% / ${tail.omega_ratio ?? "—"}`],
          ["CUSUM (S+ / S-)", `${cusum.s_pos ?? "—"} / ${cusum.s_neg ?? "—"}`],
        ]
      : [
          ["Return Consistency", ss.twr_ann_pct != null ? `${ss.twr_ann_pct.toFixed(1)}% TWR` : "—"],
          ["Skill Confidence (PSR)", psr.psr_pct != null ? `${psr.psr_pct.toFixed(0)}% above cash` : "—"],
          ["Downside Pain (Ulcer)", tail.ulcer_index != null ? `${tail.ulcer_index.toFixed(1)} index` : "—"],
          ["Worst 5% Month (CVaR)", tail.cvar_95_monthly_pct != null ? `${tail.cvar_95_monthly_pct.toFixed(1)}%` : "—"],
          ["Regime Drift (CUSUM)", cusum.alert ? `Alert (${cusum.direction})` : "Within normal band"],
        ];

  for (const [k, v] of statItems) {
    const box = document.createElement("div");
    box.className = "mini-stat";
    const kEl = document.createElement("div");
    kEl.className = "k";
    kEl.textContent = k;
    const vEl = document.createElement("div");
    vEl.className = "v";
    vEl.textContent = v;
    box.append(kEl, vEl);
    statGrid.appendChild(box);
  }

  // Structural guardrails
  const st = weekly.structural || {};
  const gWrap = document.getElementById("structural-guardrails");
  gWrap.replaceChildren();
  for (const row of st.allocation_drift || []) {
    const item = document.createElement("div");
    item.className = "drift-row";
    const lbl = document.createElement("div");
    lbl.className = "drift-labels";
    const nSpan = document.createElement("span");
    nSpan.textContent = row.short_name;
    const vSpan = document.createElement("span");
    vSpan.textContent = `${row.actual_weight_pct.toFixed(1)}% vs ${row.target_weight_pct.toFixed(0)}% target`;
    lbl.append(nSpan, vSpan);

    const track = document.createElement("div");
    track.className = "bar-track";
    const fill = document.createElement("div");
    fill.className = `bar-fill ${Math.abs(row.drift_pct) > 5 ? "warn" : ""}`;
    fill.style.width = `${Math.min(100, row.actual_weight_pct)}%`;
    track.appendChild(fill);
    item.append(lbl, track);
    gWrap.appendChild(item);
  }

  const scP = document.createElement("p");
  scP.className = "muted";
  scP.textContent = `Small Cap + ESG Combined: ${st.smallcap_esg_weight_pct}% vs ${st.smallcap_esg_cap_pct}% cap.`;
  gWrap.appendChild(scP);

  for (const fl of st.qualitative_flags || []) {
    const fDiv = document.createElement("div");
    fDiv.className = "disclosure-note";
    fDiv.textContent = `${fl.scope} · ${fl.factor}: ${fl.detail}`;
    gWrap.appendChild(fDiv);
  }

  // 5x5 Crisis Correlation Matrix + CCR
  const divInfo = ss.diversification_and_crisis || {};
  const crisis = divInfo.crisis_correlation || {};
  const matWrap = document.getElementById("crisis-matrix-wrap");
  matWrap.replaceChildren();
  if ((crisis.matrix || []).length > 0) {
    const tbl = document.createElement("table");
    tbl.className = "matrix-table";
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    hr.appendChild(document.createElement("th"));
    for (const lbl of crisis.labels) {
      const th = document.createElement("th");
      th.textContent = lbl.split(" ")[0];
      hr.appendChild(th);
    }
    thead.appendChild(hr);
    tbl.appendChild(thead);

    const tbody = document.createElement("tbody");
    crisis.matrix.forEach((rowVals, i) => {
      const tr = document.createElement("tr");
      const rh = document.createElement("th");
      rh.textContent = crisis.labels[i].split(" ")[0];
      tr.appendChild(rh);
      rowVals.forEach((val) => {
        const td = document.createElement("td");
        td.textContent = val != null ? val.toFixed(2) : "—";
        if (val != null) {
          const intensity = Math.max(0, Math.min(0.45, val * 0.4));
          td.style.backgroundColor = `rgba(180, 105, 14, ${intensity.toFixed(2)})`;
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    tbl.appendChild(tbody);
    matWrap.appendChild(tbl);
  }

  const rcWrap = document.getElementById("risk-contrib-wrap");
  rcWrap.replaceChildren();
  const rcNote = document.createElement("p");
  rcNote.className = "muted";
  const topRc = (divInfo.risk_contributions || []).map((r) => `${r.short_name}: ${r.ccr_pct}%`).join(" · ");
  rcNote.textContent = `Diversification Ratio ${divInfo.diversification_ratio ?? "—"} | Portfolio Vol ${divInfo.portfolio_ann_vol_pct ?? "—"}% | Risk Share (CCR): ${topRc}`;
  rcWrap.appendChild(rcNote);

  // RBSA summary
  const rbsa = ss.rbsa_style_drift || {};
  const rbsaBox = document.getElementById("rbsa-summary");
  if (rbsa.recent_18m) {
    const wStr = Object.entries(rbsa.recent_18m.weights_pct || {})
      .map(([k, v]) => `${k}: ${v}%`)
      .join(" · ");
    rbsaBox.textContent = `RBSA Effective Style (Recent 18M, R²=${rbsa.recent_18m.r_squared}): ${wStr} ${rbsa.drift_detected ? "⚠ Style drift >= 15pp detected vs prior 18M" : "(Consistent style)"}`;
  } else {
    rbsaBox.textContent = `RBSA Style Drift: ${rbsa.reason || "Insufficient overlapping factor history"}`;
  }

  // Per-fund Quant table
  const wfHead = document.getElementById("weekly-funds-thead");
  const wfBody = document.getElementById("weekly-funds-tbody");
  wfHead.replaceChildren();
  wfBody.replaceChildren();
  const wCols = ["Fund", "3Y CAGR", "5Y CAGR", "Alpha (HAC)", "PSR", "95% CVaR", "2Y Roll Med", "3Y Roll Med"];
  const whr = document.createElement("tr");
  wCols.forEach((c) => {
    const th = document.createElement("th");
    th.textContent = c;
    whr.appendChild(th);
  });
  wfHead.appendChild(whr);

  for (const [code, fq] of Object.entries(weekly.funds_quant || {})) {
    const tr = document.createElement("tr");
    tr.addEventListener("click", () => openExplanation(`exp_fund_${code}`, explanations, state.mode));
    const vals = [
      fq.short_name,
      fq.cagr_3y_pct != null ? `${fq.cagr_3y_pct}%` : "N/A",
      fq.cagr_5y_pct != null ? `${fq.cagr_5y_pct}%` : "N/A",
      fq.jensen_alpha_hac?.alpha_ann_pct != null ? `${fq.jensen_alpha_hac.alpha_ann_pct}%` : "—",
      fq.psr_ir?.psr_pct != null ? `${fq.psr_ir.psr_pct}%` : "—",
      fq.tail_drawdown?.cvar_95_monthly_pct != null ? `${fq.tail_drawdown.cvar_95_monthly_pct}%` : "—",
      fq.rolling_2y_sip?.median_pct != null ? `${fq.rolling_2y_sip.median_pct}%` : "N/A",
      fq.rolling_3y_sip?.median_pct != null ? `${fq.rolling_3y_sip.median_pct}%` : "N/A",
    ];
    vals.forEach((v) => {
      const td = document.createElement("td");
      td.textContent = v;
      tr.appendChild(td);
    });
    wfBody.appendChild(tr);
  }

  // Peer category tables
  const peerWrap = document.getElementById("peer-rankings-wrap");
  peerWrap.replaceChildren();
  for (const [bucket, label] of [
    ["small_cap", "Small Cap Category Context"],
    ["esg_ethical", "ESG / Ethical Category Context"],
  ]) {
    const box = document.createElement("div");
    const h4 = document.createElement("h3");
    h4.textContent = label;
    box.appendChild(h4);

    const tbl = document.createElement("table");
    tbl.className = "data-table";
    const tb = document.createElement("tbody");
    for (const pRow of (weekly.peer_rankings?.[bucket] || []).slice(0, 6)) {
      const tr = document.createElement("tr");
      for (const txt of [
        `${pRow.name}${pRow.is_held ? " (Held)" : ""}`,
        pRow.cagr_3y_pct != null ? `3Y ${pRow.cagr_3y_pct}%` : "3Y N/A",
        `TER ${pRow.ter_pct}%`,
      ]) {
        const td = document.createElement("td");
        td.textContent = txt;
        tr.appendChild(td);
      }
      tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    box.appendChild(tbl);
    peerWrap.appendChild(box);
  }
}

async function ensureHistoryLoaded() {
  if (!state.history) {
    state.history = await loadHistorySeries();
  }
  const pinsRow = document.getElementById("chart-pins-row");
  pinsRow.replaceChildren();
  for (const pin of state.history.event_pins || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pin-btn";
    btn.textContent = `📌 ${pin.label} (${pin.date})`;
    btn.addEventListener("click", () => openExplanation(pin.explanation_id, state.bundle.explanations, state.mode));
    pinsRow.appendChild(btn);
  }
  renderTrajectoryChart(state.history, state.range, openHistoricalDateInspect);
}

function wireEvents() {
  document.querySelectorAll("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.view = btn.dataset.view;
      document.querySelectorAll("[data-view]").forEach((b) => b.classList.toggle("active", b === btn));
      document.getElementById("view-daily").hidden = state.view !== "daily";
      document.getElementById("view-weekly").hidden = state.view !== "weekly";
      if (state.view === "weekly") renderWeeklyView();
    });
  });

  document.querySelectorAll("[data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      document.querySelectorAll("[data-mode]").forEach((b) => b.classList.toggle("active", b === btn));
      renderFundsTable();
      if (state.view === "weekly") renderWeeklyView();
    });
  });

  document.querySelectorAll("[data-range]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.range = btn.dataset.range;
      document.querySelectorAll("[data-range]").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.history) renderTrajectoryChart(state.history, state.range, openHistoricalDateInspect);
    });
  });

  document.querySelectorAll("[data-newscat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsCategory = btn.dataset.newscat;
      document.querySelectorAll("[data-newscat]").forEach((b) => b.classList.toggle("active", b === btn));
      renderNews();
    });
  });

  document.querySelectorAll("[data-explain]").forEach((btn) => {
    btn.addEventListener("click", () => openExplanation(btn.dataset.explain, state.bundle.explanations, state.mode));
  });
}

async function boot() {
  initAdvisorDrawer();
  wireEvents();

  state.bundle = await loadInitialBundle();
  document.getElementById("amfi-date-pill").textContent = `AMFI Date: ${state.bundle.daily.common_amfi_date}`;
  initHealthPanel(state.bundle.health);
  renderKpiStrip();
  renderSignals();
  renderFundsTable();
  renderNews();

  // Default open the daily explanation in desktop rail without covering mobile
  openExplanation("exp_daily_move", state.bundle.explanations, state.mode);
  document.getElementById("advisor-drawer").classList.remove("mobile-open");

  await ensureHistoryLoaded();
}

boot().catch((err) => {
  console.error("Failed to initialize Calm Signal:", err);
  document.getElementById("kpi-strip").textContent = "Unable to load Calm Signal data snapshots.";
});
