/**
 * Main DhyaanDo Paisa application controller: view/mode routing, editorial micro-graphs,
 * clickable insights via Advisor Lens, and lazy history loading.
 */

import { isSafeHttpsUrl, initAdvisorDrawer, openChartInsight, openExplanation } from "./advisorDrawer.js";
import {
  renderGoalConeChart,
  renderMicro1yChart,
  renderRiskShareChart,
  renderRollingSipChart,
  renderTrajectoryChart,
} from "./chartRenderer.js";
import { loadHistorySeries, loadInitialBundle } from "./dataClient.js";
import { initHealthPanel } from "./healthPanel.js";
import { initOnboardingModal } from "./onboardingModal.js";

const PALETTE_CLASSES = ["c-blue", "c-green", "c-amber", "c-pink", "c-cyan"];

function getFundColorClass(code) {
  const funds = state.bundle?.daily?.funds ? Object.keys(state.bundle.daily.funds) : [];
  const idx = funds.indexOf(String(code));
  return PALETTE_CLASSES[(idx >= 0 ? idx : 0) % PALETTE_CLASSES.length];
}

const state = {
  view: "daily",
  mode: "simple",
  range: "5Y",
  trajectoryMode: "growth",
  newsCategory: "all",
  showAllNews: false,
  privacyMasked: sessionStorage.getItem("dp_privacy_masked") === "1",
  bundle: null,
  history: null,
};

function fmtInr(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  if (state.privacyMasked) return "₹•••••";
  return `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

function fmtNum(v, digits = 2) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(digits);
}

function fmtSignedPct(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function triggerInsight(ctx, sourceEl = null) {
  openChartInsight(ctx, state.bundle, state.history, state.mode, sourceEl);
}

function renderHeroSummary() {
  const { daily } = state.bundle;
  const p = daily.portfolio || {};
  const vix = daily.live_regime?.india_vix_yf || {};
  const vixVal = vix.close != null ? Number(vix.close) : null;

  const frozenList = Object.values(daily.funds || {}).filter((f) => !f.active || f.status === "frozen");
  const sipLabel = p.monthly_sip_total_inr > 0 ? `${fmtInr(p.monthly_sip_total_inr)}/mo SIP` : "Portfolio Tracking";
  document.getElementById("hero-eyebrow").textContent =
    `AMFI Valuation: ${daily.common_amfi_date || "—"} · ${sipLabel}`;

  const calmVix = vixVal == null || vixVal < 15;
  const calmDay = p.day_pct == null || Math.abs(Number(p.day_pct)) < 1.25;
  document.getElementById("hero-headline").textContent =
    calmVix && calmDay ? "All calm today. Nothing needs you." : "Steady on course. Check context.";

  const nextNote = frozenList.length
    ? `${frozenList.length} paused holding(s) tracked without fresh SIPs.`
    : "SIP schedules act as reminders; add verified allotments as they arrive.";
  document.getElementById("hero-sub").textContent =
    `Your portfolio stands at ${fmtInr(p.current)} (${fmtSignedPct(p.day_pct)} today). ${nextNote}`;

  const tilesWrap = document.getElementById("hero-tiles");
  tilesWrap.replaceChildren();
  const gainStr = p.cost_basis_status === "unavailable" ? "—" : fmtSignedPct(p.pnl_pct);
  const xirrLabel = p.xirr_scope === "since_tracking_start" ? "XIRR (Since tracking)" : "Portfolio XIRR";
  const xirrVal = p.xirr_pct != null ? `${fmtNum(p.xirr_pct)}%` : (p.xirr_scope === "unavailable_snapshot_only" ? "Snapshot" : "—");
  const tiles = [
    { cls: "blue", label: "Worth now", val: fmtInr(p.current), exp: "exp_daily_move" },
    { cls: "green", label: "Total gain", val: gainStr, exp: "exp_daily_move" },
    { cls: "amber", label: xirrLabel, val: xirrVal, exp: "exp_goal_cone" },
  ];
  for (const t of tiles) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `hero-tile ${t.cls}`;
    btn.addEventListener("click", () => triggerInsight({ chartId: "hero_tile", explanationId: t.exp }, btn));

    const l = document.createElement("div");
    l.className = "tile-l";
    l.textContent = t.label;
    const v = document.createElement("div");
    v.className = "tile-v";
    v.textContent = t.val;
    btn.append(l, v);
    tilesWrap.appendChild(btn);
  }

  const moodWrap = document.getElementById("vix-mood-wrap");
  moodWrap.replaceChildren();
  moodWrap.onclick = () => triggerInsight({ chartId: "vix_mood", explanationId: "exp_drawdown_regime" }, moodWrap);

  const eb = document.createElement("div");
  eb.className = "eyebrow";
  eb.textContent = "Market mood · India VIX";
  const trackWrap = document.createElement("div");
  trackWrap.className = "vix-track-wrap";

  const marker = document.createElement("span");
  marker.className = "vix-marker";
  const pct = vixVal != null ? Math.max(5, Math.min(95, (vixVal / 30) * 100)) : 40;
  marker.style.left = `${pct.toFixed(1)}%`;
  marker.textContent = `VIX ${vixVal != null ? vixVal.toFixed(2) : "N/A"} · ${daily.live_regime?.vix_regime || "calm"}`;

  const zones = document.createElement("div");
  zones.className = "vix-zones";
  const z1 = document.createElement("div");
  z1.className = "vix-z1";
  const z2 = document.createElement("div");
  z2.className = "vix-z2";
  const z3 = document.createElement("div");
  z3.className = "vix-z3";
  zones.append(z1, z2, z3);

  const labels = document.createElement("div");
  labels.className = "vix-labels";
  for (const txt of ["Calm <15", "Elevated 15–22", "Fear >22"]) {
    const s = document.createElement("span");
    s.textContent = txt;
    labels.appendChild(s);
  }
  trackWrap.append(marker, zones);
  moodWrap.append(eb, trackWrap, labels);
}

function makeBarButton(label, pctWidth, colorClass, valText, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "bar-btn";
  btn.addEventListener("click", () => onClick(btn));

  const lbl = document.createElement("span");
  lbl.className = "bar-lbl";
  lbl.textContent = label;
  const well = document.createElement("div");
  well.className = "bar-well";
  const inner = document.createElement("div");
  inner.className = `bar-inner ${colorClass}`;
  inner.style.width = `${Math.max(0, Math.min(100, pctWidth)).toFixed(1)}%`;
  well.appendChild(inner);

  const val = document.createElement("span");
  val.className = "bar-val";
  val.textContent = valText;
  btn.append(lbl, well, val);
  return btn;
}

function renderMicroGraphs() {
  const { daily, weekly } = state.bundle;
  const p = daily.portfolio || {};
  const tri = daily.benchmarks?.nifty50_tri || {};
  const funds = daily.funds || {};
  const cone = weekly?.statistical_suite?.goal_cone || {};

  // 1. Did I keep up with the market today?
  const b1 = document.getElementById("micro-1d-body");
  b1.replaceChildren();
  const port1d = Number(p.day_pct || 0);
  const tri1d = Number(tri.day_pct || 0);
  const maxAbs1d = Math.max(
    0.5,
    Math.abs(port1d),
    Math.abs(tri1d),
    ...Object.values(funds).map((f) => Math.abs(Number(f.day_pct || 0)))
  );
  b1.appendChild(
    makeBarButton(
      "Nifty TRI",
      (Math.abs(tri1d) / maxAbs1d) * 100,
      "c-blue",
      fmtSignedPct(tri1d),
      (el) => triggerInsight({ chartId: "micro_1d", explanationId: "exp_daily_move" }, el)
    )
  );
  b1.appendChild(
    makeBarButton(
      "Portfolio",
      (Math.abs(port1d) / maxAbs1d) * 100,
      port1d >= 0 ? "c-green" : "c-coral",
      fmtSignedPct(port1d),
      (el) => triggerInsight({ chartId: "micro_1d", explanationId: "exp_daily_move" }, el)
    )
  );
  for (const [code, f] of Object.entries(funds).slice(0, 3)) {
    const fd = Number(f.day_pct || 0);
    b1.appendChild(
      makeBarButton(
        f.short_name,
        (Math.abs(fd) / maxAbs1d) * 100,
        fd >= 0 ? getFundColorClass(code) : "c-coral",
        fmtSignedPct(fd),
        (el) => triggerInsight({ chartId: "micro_1d_fund", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, el)
      )
    );
  }
  const spread1d = tri.alpha_1d_pct != null ? Number(tri.alpha_1d_pct) : port1d - tri1d;
  document.getElementById("micro-1d-simple").textContent =
    `You moved ${fmtSignedPct(port1d)}; market moved ${fmtSignedPct(tri1d)} (${spread1d >= 0 ? "ahead" : "behind"} by ${Math.abs(spread1d).toFixed(2)} pts).`;
  document.getElementById("micro-1d-quant").textContent =
    `1D spread ${fmtSignedPct(spread1d)} · portfolio ${fmtInr(p.day_inr)} · TRI ${fmtSignedPct(tri1d)}`;

  // 2. Am I on track for 36M goal?
  const b2 = document.getElementById("micro-goal-body");
  b2.replaceChildren();
  const target = Number(p.target_corpus_inr || 136000);
  const inv = Number(p.invested || 0);
  const gain = Math.max(0, Number(p.current || 0) - inv);
  const progPct = Number(p.progress_pct || ((Number(p.current || 0) / target) * 100));

  const mWrap = document.createElement("div");
  mWrap.className = "goal-meter-wrap";
  const here = document.createElement("span");
  here.className = "goal-here";
  here.style.left = `${Math.max(12, Math.min(88, progPct)).toFixed(1)}%`;
  here.textContent = `You · ${fmtInr(p.current)} (${progPct.toFixed(1)}%)`;

  const track = document.createElement("div");
  track.className = "goal-track";
  track.addEventListener("click", () =>
    triggerInsight(
      { chartId: "goal_cone", explanationId: "exp_goal_cone", datum: { label: "Current Progress", value: p.current, goalCone: cone } },
      track
    )
  );
  const invFill = document.createElement("div");
  invFill.className = "goal-fill-inv";
  invFill.style.width = `${Math.min(100, (inv / target) * 100).toFixed(2)}%`;
  const gainFill = document.createElement("div");
  gainFill.className = "goal-fill-gain";
  gainFill.style.width = `${Math.min(100, (gain / target) * 100).toFixed(2)}%`;
  track.append(invFill, gainFill);

  const ticks = document.createElement("div");
  ticks.className = "goal-ticks";
  for (const lbl of ["₹0", fmtInr(target / 2), fmtInr(target)]) {
    const sp = document.createElement("span");
    sp.textContent = lbl;
    ticks.appendChild(sp);
  }
  mWrap.append(here, track, ticks);
  b2.appendChild(mWrap);

  const rem = Math.max(0, target - Number(p.current || 0));
  const bootMed = cone.bootstrap?.median_inr;
  document.getElementById("micro-goal-simple").textContent =
    `${fmtInr(p.current)} built, ${fmtInr(rem)} to reach ${fmtInr(target)} (${progPct.toFixed(1)}% done).`;
  document.getElementById("micro-goal-quant").textContent =
    `progress ${progPct.toFixed(2)}% · Bootstrap P50 ${fmtInr(bootMed)} · L=6m`;

  // 3. What did I put in, and what is it worth?
  const b3 = document.getElementById("micro-worth-body");
  b3.replaceChildren();
  const maxFundVal = Math.max(1, ...Object.values(funds).map((f) => Math.max(Number(f.invested || 0), Number(f.current || 0))));
  for (const [code, f] of Object.entries(funds)) {
    const rowBtn = document.createElement("button");
    rowBtn.type = "button";
    rowBtn.className = "paired-row";
    rowBtn.addEventListener("click", () =>
      triggerInsight({ chartId: "micro_worth", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, rowBtn)
    );
    const hd = document.createElement("div");
    hd.className = "paired-head";
    const nm = document.createElement("span");
    nm.textContent = f.short_name;
    const vl = document.createElement("span");
    vl.textContent = `${fmtInr(f.invested)} → ${fmtInr(f.current)}`;
    hd.append(nm, vl);

    const bars = document.createElement("div");
    bars.className = "paired-bars";
    const l1 = document.createElement("div");
    l1.className = "paired-line c-stone";
    l1.style.width = `${Math.max(3, (Number(f.invested || 0) / maxFundVal) * 100).toFixed(1)}%`;
    const l2 = document.createElement("div");
    l2.className = `paired-line ${Number(f.pnl || 0) >= 0 ? "c-green" : "c-coral"}`;
    l2.style.width = `${Math.max(3, (Number(f.current || 0) / maxFundVal) * 100).toFixed(1)}%`;
    bars.append(l1, l2);
    rowBtn.append(hd, bars);
    b3.appendChild(rowBtn);
  }
  document.getElementById("micro-worth-simple").textContent =
    `Put in ${fmtInr(p.invested)} total; worth ${fmtInr(p.current)} (+${fmtInr(p.pnl)} gain).`;
  document.getElementById("micro-worth-quant").textContent =
    `XIRR ${fmtNum(p.xirr_pct)}% · TWR ${fmtNum(weekly?.statistical_suite?.twr_ann_pct)}% · P&L ${fmtSignedPct(p.pnl_pct)}`;

  // 4. How is my money meant to be split?
  const b4 = document.getElementById("micro-split-body");
  b4.replaceChildren();
  const driftRows = weekly?.structural?.allocation_drift || [];
  for (const row of driftRows) {
    const code = row.scheme_code;
    b4.appendChild(
      makeBarButton(
        row.short_name,
        Number(row.actual_weight_pct || 0),
        getFundColorClass(code),
        `${fmtNum(row.actual_weight_pct, 1)}% / ${fmtNum(row.target_weight_pct, 0)}%`,
        (el) => triggerInsight({ chartId: "micro_split", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, el)
      )
    );
  }
  const st = weekly?.structural || {};
  const frozenRows = st.frozen_holdings || [];
  const frozenNote = frozenRows.length
    ? ` · ${frozenRows.map((fh) => `${fh.short_name} paused`).join(", ")}`
    : " · all holdings active";
  document.getElementById("micro-split-simple").textContent =
    `Small+ESG weight is ${fmtNum(st.smallcap_esg_weight_pct, 1)}% (limit ${fmtNum(st.smallcap_esg_cap_pct, 0)}%).`;
  document.getElementById("micro-split-quant").textContent =
    `Small+ESG ${fmtNum(st.smallcap_esg_weight_pct)}% / ${fmtNum(st.smallcap_esg_cap_pct)}% cap${frozenNote}`;

  // 5. Last 1 year: funds vs market (Chart.js canvas)
  renderMicro1yChart(funds, (ctx) => triggerInsight(ctx, document.getElementById("card-micro-1y")));
  const alphaList = Object.values(funds).filter((f) => f.alpha_1y_pct != null);
  const beatCount = alphaList.filter((f) => Number(f.alpha_1y_pct) >= 0).length;
  document.getElementById("micro-1y-simple").textContent =
    `${beatCount} of ${alphaList.length} funds beat their category index over the last 1 year.`;
  document.getElementById("micro-1y-quant").textContent =
    `1Y Nifty TRI ${fmtSignedPct(tri.ret_1y_pct)} · click any bar for fund alpha & flags`;

  // 6. Where does my monthly SIP go?
  const b6 = document.getElementById("micro-sip-body");
  b6.replaceChildren();
  const totalSip = Math.max(1, Number(p.monthly_sip_total_inr || 0));
  const stack = document.createElement("div");
  stack.className = "stacked-sip";
  const leg = document.createElement("div");
  leg.className = "legend-grid";

  const entriesList = Object.entries(funds);
  const activeCount = entriesList.filter(([, f]) => f.active && Number(f.monthly_sip_inr || 0) > 0).length;
  const pausedNames = entriesList.filter(([, f]) => !f.active || Number(f.monthly_sip_inr || 0) <= 0).map(([, f]) => f.short_name);

  entriesList.forEach(([code, f], idx) => {
    const amt = Number(f.monthly_sip_inr || 0);
    const colCls = getFundColorClass(code);
    if (amt > 0) {
      const seg = document.createElement("button");
      seg.type = "button";
      seg.className = `stacked-seg ${colCls} ${idx % 3 === 1 ? "light-ink" : ""}`;
      seg.style.width = `${((amt / totalSip) * 100).toFixed(1)}%`;
      seg.textContent = `${Math.round((amt / totalSip) * 100)}%`;
      seg.title = `${f.short_name}: ${fmtInr(amt)}/mo`;
      seg.addEventListener("click", () =>
        triggerInsight({ chartId: "micro_sip", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, seg)
      );
      stack.appendChild(seg);
    }

    const li = document.createElement("button");
    li.type = "button";
    li.className = "legend-item";
    li.addEventListener("click", () =>
      triggerInsight(
        { chartId: "micro_sip", explanationId: !f.active ? "exp_frozen_recovery" : `exp_fund_${code}`, datum: { schemeCode: code } },
        li
      )
    );
    const sw = document.createElement("span");
    sw.className = `swatch ${colCls}`;
    const txt = document.createElement("span");
    txt.textContent = amt > 0 ? `${f.short_name} (${fmtInr(amt)})` : `${f.short_name} (Paused)`;
    li.append(sw, txt);
    leg.appendChild(li);
  });
  b6.append(stack, leg);
  document.getElementById("micro-sip-simple").textContent = pausedNames.length
    ? `${fmtInr(p.monthly_sip_total_inr)} active monthly SIP. Paused: ${pausedNames.join(", ")}.`
    : `${fmtInr(p.monthly_sip_total_inr)} active monthly SIP across ${activeCount} fund(s).`;
  document.getElementById("micro-sip-quant").textContent =
    `active ${activeCount}/${entriesList.length} schemes · stamp duty 0.005%`;
}

function renderSignals() {
  const { daily } = state.bundle;
  const wrap = document.getElementById("signals-strip");
  wrap.replaceChildren();
  for (const sig of daily.signals || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `signal-chip ${sig.severity}`;
    btn.textContent = `${sig.severity.toUpperCase()} · ${sig.title}`;
    btn.addEventListener("click", () =>
      triggerInsight({ chartId: "signal", explanationId: sig.explanation_id }, btn)
    );
    wrap.appendChild(btn);
  }
}

function renderFundsTable() {
  const { daily } = state.bundle;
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
    tr.addEventListener("click", () =>
      triggerInsight({ chartId: "fund_row", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, tr)
    );

    const cells =
      state.mode === "quant"
        ? [
            f.short_name,
            f.status,
            `${fmtNum(f.weight_pct, 1)}%`,
            fmtNum(f.latest_nav, 2),
            fmtInr(f.current),
            fmtSignedPct(f.day_pct),
            f.xirr_suppressed ? "<180d" : `${fmtNum(f.xirr_pct, 2)}%`,
            f.alpha_1y_pct != null ? fmtSignedPct(f.alpha_1y_pct) : "—",
            `${fmtNum(f.drawdown_full_curr_pct, 2)}%`,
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

function renderDipBars() {
  const { daily } = state.bundle;
  const wrap = document.getElementById("dip-dd-bars");
  wrap.replaceChildren();
  const funds = Object.entries(daily.funds || {});
  const worstScale = Math.max(10, ...funds.map(([, f]) => Math.abs(Number(f.max_dd_full_pct || 0))));

  for (const [code, f] of funds) {
    const curr = Math.abs(Number(f.drawdown_full_curr_pct || 0));
    const maxDd = Math.abs(Number(f.max_dd_full_pct || 0));

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "dip-row";
    btn.addEventListener("click", () =>
      triggerInsight({ chartId: "dip_bar", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, btn)
    );

    const hd = document.createElement("div");
    hd.className = "dip-head";
    const nm = document.createElement("span");
    nm.textContent = f.short_name;
    const vl = document.createElement("span");
    vl.textContent = `Now -${curr.toFixed(2)}% vs Worst -${maxDd.toFixed(1)}%`;
    hd.append(nm, vl);

    const track = document.createElement("div");
    track.className = "dip-track";
    const maxEl = document.createElement("div");
    maxEl.className = "dip-max";
    maxEl.style.width = `${Math.min(100, (maxDd / worstScale) * 100).toFixed(1)}%`;
    const currEl = document.createElement("div");
    currEl.className = "dip-curr";
    currEl.style.width = `${Math.max(1.5, Math.min(100, (curr / worstScale) * 100)).toFixed(1)}%`;
    track.append(maxEl, currEl);

    btn.append(hd, track);
    wrap.appendChild(btn);
  }
}

const NEWS_CAT_LABELS = {
  all: "All",
  official_regulatory: "RBI / SEBI",
  indian_business_mf: "India MF",
  india_world_news: "India & World",
  global_macro: "Global Macro",
  tech_auto_innovation: "Tech & Auto",
};

function renderNews() {
  const { news, health } = state.bundle;
  const allItems = news.items || [];

  document.querySelectorAll("[data-newscat]").forEach((btn) => {
    const cat = btn.dataset.newscat;
    const count = cat === "all" ? allItems.length : news.category_counts?.[cat] ?? allItems.filter((x) => x.category === cat).length;
    btn.textContent = `${NEWS_CAT_LABELS[cat] || cat} (${count})`;
  });

  const missingNote = document.getElementById("news-missing-note");
  const failedFeeds = health?.providers?.rss?.feeds_failed || [];
  if (failedFeeds.length > 0 && (state.newsCategory === "all" || state.newsCategory === "official_regulatory")) {
    missingNote.hidden = false;
    missingNote.textContent = `Upstream feed notice: ${failedFeeds.join(", ")} could not be reached in this snapshot; remaining verified sources are shown.`;
  } else {
    missingNote.hidden = true;
  }

  const wrap = document.getElementById("news-list");
  wrap.replaceChildren();
  const filtered = allItems.filter((item) => state.newsCategory === "all" || item.category === state.newsCategory);
  const toggleBtn = document.getElementById("news-toggle-btn");

  if (state.newsCategory === "all" && filtered.length > 6) {
    toggleBtn.hidden = false;
    toggleBtn.textContent = state.showAllNews ? "Show fewer" : `Show all ${filtered.length}`;
  } else {
    toggleBtn.hidden = true;
  }

  const visible = state.newsCategory === "all" && !state.showAllNews ? filtered.slice(0, 6) : filtered;
  if (visible.length === 0) {
    const emptyP = document.createElement("p");
    emptyP.className = "muted";
    emptyP.textContent = "No qualifying articles matched this filter in the current snapshot.";
    wrap.appendChild(emptyP);
    return;
  }

  for (const item of visible) {
    const card = document.createElement("div");
    card.className = "news-card";

    const meta = document.createElement("div");
    meta.className = "news-meta";
    const srcSpan = document.createElement("span");
    srcSpan.textContent = item.source;
    const catPill = document.createElement("span");
    catPill.className = `news-cat-pill ${item.category}`;
    catPill.textContent = NEWS_CAT_LABELS[item.category] || item.category;
    const dtSpan = document.createElement("span");
    dtSpan.textContent = String(item.published_utc || "").slice(0, 10);
    meta.append(srcSpan, catPill, dtSpan);

    const h4 = document.createElement("h4");
    h4.className = "news-title";
    if (isSafeHttpsUrl(item.url)) {
      const a = document.createElement("a");
      a.href = item.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = item.title;
      h4.appendChild(a);
    } else {
      h4.textContent = item.title;
    }

    const sum = document.createElement("p");
    sum.className = "news-summary";
    sum.textContent = item.summary;

    card.append(meta, h4, sum);
    wrap.appendChild(card);
  }
}

function renderRbsaBars(rbsa) {
  const wrap = document.getElementById("rbsa-bars");
  wrap.replaceChildren();
  const rows = [
    ["Prior 18M", rbsa?.prior_18m?.weights_pct],
    ["Recent 18M", rbsa?.recent_18m?.weights_pct],
  ].filter(([, w]) => w && Object.keys(w).length > 0);
  if (!rows.length) return;

  const palette = ["c-blue", "c-green", "c-amber"];
  for (const [label, weights] of rows) {
    const row = document.createElement("div");
    row.className = "rbsa-bar-row";
    const lbl = document.createElement("span");
    lbl.className = "rbsa-bar-lbl";
    lbl.textContent = label;
    const track = document.createElement("div");
    track.className = "rbsa-bar-track";

    Object.entries(weights).forEach(([k, pct], idx) => {
      const seg = document.createElement("div");
      seg.className = `stacked-seg ${palette[idx % palette.length]} ${idx > 0 ? "light-ink" : ""}`;
      seg.style.width = `${Math.max(0, Number(pct || 0)).toFixed(1)}%`;
      seg.textContent = Number(pct) >= 8 ? `${k.split(" ")[0]} ${pct}%` : `${pct}%`;
      track.appendChild(seg);
    });
    row.append(lbl, track);
    wrap.appendChild(row);
  }
}

function renderWeeklyView() {
  const { weekly } = state.bundle;
  if (!weekly) return;

  const notes = weekly.methodology_notes || {};
  document.getElementById("weekly-methodology-note").textContent =
    `${notes.rolling_overlap_disclosure || ""} ${notes.horizon_warning || ""}`.trim();

  const ss = weekly.statistical_suite || {};
  const cone = ss.goal_cone || {};

  const boot = cone.bootstrap || {};
  const det = cone.deterministic || {};
  const coneStats = document.getElementById("goal-cone-stats");
  coneStats.replaceChildren();
  for (const [k, rawVal, barLabel] of [
    ["Bootstrap P25", boot.p25_inr, "P25 Cautious"],
    ["Bootstrap Median", boot.median_inr, "Median (P50)"],
    ["Bootstrap P75", boot.p75_inr, "P75 Strong"],
    ["Linear Median", det.median_corpus_inr, "Linear Median"],
  ]) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "mini-stat";
    btn.addEventListener("click", () =>
      triggerInsight({ chartId: "goal_cone", explanationId: "exp_goal_cone", datum: { label: barLabel, value: rawVal, goalCone: cone } }, btn)
    );
    const kEl = document.createElement("div");
    kEl.className = "k";
    kEl.textContent = k;
    const vEl = document.createElement("div");
    vEl.className = "v";
    vEl.textContent = fmtInr(rawVal);
    btn.append(kEl, vEl);
    coneStats.appendChild(btn);
  }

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
          ["TWR vs XIRR", `${ss.twr_ann_pct ?? "—"}% / ${ss.xirr_pct ?? "—"}%`, "exp_jensen_alpha"],
          ["Jensen Alpha (HAC)", `${alpha.alpha_ann_pct ?? "—"}% (t=${alpha.t_stat_hac ?? "—"})`, "exp_jensen_alpha"],
          ["PSR / Info Ratio", `${psr.psr_pct ?? "—"}% / ${psr.information_ratio ?? "—"}`, "exp_psr_ir"],
          ["TM / HM Gamma", `${timing.tm_gamma ?? "—"} / ${timing.hm_gamma ?? "—"}`, "exp_jensen_alpha"],
          ["Ulcer / Calmar 3Y", `${tail.ulcer_index ?? "—"} / ${tail.calmar_3y ?? "—"}`, "exp_drawdown_regime"],
          ["95% CVaR / Omega", `${tail.cvar_95_monthly_pct ?? "—"}% / ${tail.omega_ratio ?? "—"}`, "exp_psr_ir"],
          ["CUSUM (S+ / S-)", `${cusum.s_pos ?? "—"} / ${cusum.s_neg ?? "—"}`, "exp_cusum"],
        ]
      : [
          ["Return Consistency", ss.twr_ann_pct != null ? `${fmtNum(ss.twr_ann_pct, 1)}% TWR` : "—", "exp_jensen_alpha"],
          ["Skill Confidence (PSR)", psr.psr_pct != null ? `${fmtNum(psr.psr_pct, 0)}% above cash` : "—", "exp_psr_ir"],
          ["Downside Pain (Ulcer)", tail.ulcer_index != null ? `${fmtNum(tail.ulcer_index, 1)} index` : "—", "exp_drawdown_regime"],
          ["Worst 5% Month (CVaR)", tail.cvar_95_monthly_pct != null ? `${fmtNum(tail.cvar_95_monthly_pct, 1)}%` : "—", "exp_psr_ir"],
          ["Regime Drift (CUSUM)", cusum.alert ? `Alert (${cusum.direction})` : "Within normal band", "exp_cusum"],
        ];

  for (const [k, v, expId] of statItems) {
    const box = document.createElement("button");
    box.type = "button";
    box.className = "mini-stat";
    box.addEventListener("click", () => triggerInsight({ chartId: "stat_tile", explanationId: expId }, box));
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
    item.addEventListener("click", () =>
      triggerInsight({ chartId: "drift_row", explanationId: `exp_fund_${row.scheme_code}`, datum: { schemeCode: row.scheme_code } }, item)
    );
    const lbl = document.createElement("div");
    lbl.className = "drift-labels";
    const nSpan = document.createElement("span");
    nSpan.textContent = row.short_name;
    const vSpan = document.createElement("span");
    vSpan.textContent = `${fmtNum(row.actual_weight_pct, 1)}% vs ${fmtNum(row.target_weight_pct, 0)}% target`;
    lbl.append(nSpan, vSpan);

    const track = document.createElement("div");
    track.className = "bar-track";
    const fill = document.createElement("div");
    fill.className = `bar-fill ${Math.abs(Number(row.drift_pct || 0)) > 5 ? "warn" : ""}`;
    fill.style.width = `${Math.min(100, Number(row.actual_weight_pct || 0))}%`;
    track.appendChild(fill);
    item.append(lbl, track);
    gWrap.appendChild(item);
  }

  const scP = document.createElement("p");
  scP.className = "muted";
  scP.textContent = `Small Cap + ESG Combined: ${st.smallcap_esg_weight_pct ?? "—"}% vs ${st.smallcap_esg_cap_pct ?? "—"}% cap.`;
  gWrap.appendChild(scP);

  const flags = st.qualitative_flags || [];
  if (flags.length > 0) {
    const fList = document.createElement("div");
    fList.className = "flag-list";
    for (const fl of flags) {
      const fRow = document.createElement("div");
      fRow.className = "flag-row";
      const badge = document.createElement("span");
      const sev = String(fl.severity || "info").toLowerCase();
      badge.className = `flag-badge ${sev === "watch" || sev === "warn" ? "watch" : "info"}`;
      badge.textContent = sev === "watch" || sev === "warn" ? "WATCH" : "INFO";
      const txt = document.createElement("span");
      txt.textContent = `${fl.scope} · ${fl.factor}: ${fl.detail}`;
      fRow.append(badge, txt);
      fList.appendChild(fRow);
    }
    gWrap.appendChild(fList);
  }

  // Crisis Matrix & Risk Contribution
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
      rowVals.forEach((val, j) => {
        const td = document.createElement("td");
        td.textContent = val != null ? val.toFixed(2) : "—";
        if (val != null) {
          const intensity = Math.max(0, Math.min(0.45, val * 0.4));
          td.style.backgroundColor = `rgba(255, 184, 0, ${intensity.toFixed(2)})`;
          td.addEventListener("click", () =>
            triggerInsight(
              {
                chartId: "crisis_cell",
                explanationId: "exp_diversification",
                datum: {
                  rowLabel: crisis.labels[i],
                  colLabel: crisis.labels[j],
                  value: val,
                  downMonths: crisis.down_months,
                },
              },
              td
            )
          );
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

  // RBSA bars & summary
  const rbsa = ss.rbsa_style_drift || {};
  renderRbsaBars(rbsa);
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
    tr.addEventListener("click", () =>
      triggerInsight({ chartId: "weekly_fund_row", explanationId: `exp_fund_${code}`, datum: { schemeCode: code } }, tr)
    );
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
        `TER ${pRow.ter_pct ?? "—"}%`,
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

  // Render Chart.js Weekly canvases strictly after #view-weekly is visible (avoids 0x0 resize bug)
  window.requestAnimationFrame(() => {
    renderGoalConeChart(cone, (ctx) => triggerInsight(ctx, document.getElementById("goal-cone-chart")));
    renderRiskShareChart(divInfo, (ctx) => triggerInsight(ctx, document.getElementById("risk-share-chart")));
    renderRollingSipChart(weekly.funds_quant || {}, (ctx) => triggerInsight(ctx, document.getElementById("rolling-sip-chart")));
  });
}

async function ensureHistoryLoaded() {
  if (!state.history) {
    state.history = await loadHistorySeries(state.bundle?.isDemo ?? true);
  }
  const pinsRow = document.getElementById("chart-pins-row");
  pinsRow.replaceChildren();
  for (const pin of state.history.event_pins || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pin-btn";
    btn.textContent = `📌 ${pin.label} (${pin.date})`;
    btn.addEventListener("click", () =>
      triggerInsight({ chartId: "pin", explanationId: pin.explanation_id, datum: { date: pin.date } }, btn)
    );
    pinsRow.appendChild(btn);
  }
  renderTrajectoryChart(state.history, state.range, state.trajectoryMode, (ctx) =>
    triggerInsight(ctx, document.getElementById("trajectory-chart"))
  );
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
      document.body.dataset.mode = state.mode;
      document.querySelectorAll("[data-mode]").forEach((b) => b.classList.toggle("active", b === btn));
      renderFundsTable();
      if (state.view === "weekly") renderWeeklyView();
    });
  });

  document.querySelectorAll("[data-tmode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.trajectoryMode = btn.dataset.tmode;
      document.querySelectorAll("[data-tmode]").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.history) {
        renderTrajectoryChart(state.history, state.range, state.trajectoryMode, (ctx) =>
          triggerInsight(ctx, document.getElementById("trajectory-chart"))
        );
      }
    });
  });

  document.querySelectorAll("[data-range]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.range = btn.dataset.range;
      document.querySelectorAll("[data-range]").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.history) {
        renderTrajectoryChart(state.history, state.range, state.trajectoryMode, (ctx) =>
          triggerInsight(ctx, document.getElementById("trajectory-chart"))
        );
      }
    });
  });

  document.querySelectorAll("[data-newscat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsCategory = btn.dataset.newscat;
      state.showAllNews = false;
      document.querySelectorAll("[data-newscat]").forEach((b) => b.classList.toggle("active", b === btn));
      renderNews();
    });
  });

  document.getElementById("news-toggle-btn").addEventListener("click", () => {
    state.showAllNews = !state.showAllNews;
    renderNews();
  });

  document.querySelectorAll("[data-explain]").forEach((btn) => {
    btn.addEventListener("click", () => openExplanation(btn.dataset.explain, state.bundle.explanations, state.mode, btn));
  });
}

async function boot() {
  initAdvisorDrawer();
  wireEvents();

  state.bundle = await loadInitialBundle();
  const onboard = initOnboardingModal(state.bundle.session, async () => {
    state.history = null;
    await boot();
  });

  const demoBanner = document.getElementById("demo-mode-banner");
  const demoConnectBtn = document.getElementById("demo-connect-btn");
  const authPortalBtn = document.getElementById("auth-portal-btn");
  const privacyBtn = document.getElementById("privacy-lock-btn");

  if (demoBanner) {
    demoBanner.hidden = !state.bundle.isDemo;
    const demoText = document.getElementById("demo-banner-text");
    if (demoText && state.bundle.needsSetup) {
      demoText.textContent = "Welcome! Add your SIP funds or upload a CAS PDF to replace this demo portfolio.";
    }
  }
  if (authPortalBtn) {
    authPortalBtn.textContent = state.bundle.session?.authenticated ? "My Portfolio" : "Sign in";
    authPortalBtn.onclick = () => onboard.open();
  }
  if (demoConnectBtn) {
    demoConnectBtn.onclick = () => onboard.open();
  }
  if (state.bundle.needsSetup) {
    onboard.open();
  }
  if (privacyBtn) {
    privacyBtn.setAttribute("aria-pressed", String(state.privacyMasked));
    privacyBtn.textContent = state.privacyMasked ? "Show ₹" : "Hide ₹";
    privacyBtn.onclick = () => {
      state.privacyMasked = !state.privacyMasked;
      sessionStorage.setItem("dp_privacy_masked", state.privacyMasked ? "1" : "0");
      privacyBtn.setAttribute("aria-pressed", String(state.privacyMasked));
      privacyBtn.textContent = state.privacyMasked ? "Show ₹" : "Hide ₹";
      renderHeroSummary();
      renderMicroGraphs();
      renderFundsTable();
    };
  }

  document.getElementById("amfi-date-pill").textContent = `AMFI Date: ${state.bundle.daily.common_amfi_date}`;
  initHealthPanel(state.bundle.health);
  renderHeroSummary();
  renderSignals();
  renderMicroGraphs();
  renderFundsTable();
  renderDipBars();
  renderNews();

  openChartInsight({ chartId: "micro_1d", explanationId: "exp_daily_move" }, state.bundle, state.history, state.mode);
  document.getElementById("advisor-drawer").classList.remove("mobile-open");

  await ensureHistoryLoaded();
}

boot().catch((err) => {
  console.error("Failed to initialize DhyaanDo Paisa:", err);
  const errEl = document.getElementById("hero-load-error");
  if (errEl) {
    errEl.hidden = false;
    errEl.textContent = "Unable to load DhyaanDo Paisa data snapshots.";
  }
});
