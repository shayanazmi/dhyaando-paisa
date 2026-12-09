/**
 * Sticky right-rail / mobile bottom-sheet Advisor Lens drawer.
 * Strictly renders plain text via textContent to guarantee zero XSS exposure.
 */

const drawerEl = document.getElementById("advisor-drawer");
const titleEl = document.getElementById("drawer-title");
const badgesEl = document.getElementById("drawer-badges");
const telemetryEl = document.getElementById("drawer-telemetry");
const bodyEl = document.getElementById("drawer-body");
const newsEl = document.getElementById("drawer-news");
const citationsEl = document.getElementById("drawer-citations");
const closeBtn = document.getElementById("drawer-close-btn");

export function isSafeHttpsUrl(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ""));
    return parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function setSelectedAnchor(el) {
  document.querySelectorAll(".is-selected").forEach((node) => node.classList.remove("is-selected"));
  if (el && el.classList) {
    el.classList.add("is-selected");
  }
}

export function initAdvisorDrawer() {
  closeBtn.addEventListener("click", () => {
    drawerEl.classList.remove("mobile-open");
  });
  document.addEventListener("keydown", (evt) => {
    if (evt.key === "Escape") {
      drawerEl.classList.remove("mobile-open");
    }
  });
}

function renderParagraphs(text) {
  bodyEl.replaceChildren();
  const blocks = String(text || "").split(/\n\n+/);
  for (const blk of blocks) {
    const trimmed = blk.trim();
    if (!trimmed) continue;
    const p = document.createElement("p");
    p.textContent = trimmed;
    bodyEl.appendChild(p);
  }
}

function renderTelemetryBox(heading, lines) {
  telemetryEl.replaceChildren();
  if (!lines || !lines.length) return;
  const box = document.createElement("div");
  box.className = "telemetry-box";
  const strong = document.createElement("strong");
  strong.textContent = heading;
  box.appendChild(strong);
  for (const line of lines) {
    const p = document.createElement("div");
    p.textContent = line;
    box.appendChild(p);
  }
  telemetryEl.appendChild(box);
}

function renderRelatedNews(news, dateStr, keywords) {
  newsEl.replaceChildren();
  const items = news?.items || [];
  if (!items.length) return;

  const latestNewsDate = items[0]?.published_utc?.slice(0, 10) || "";
  if (dateStr && latestNewsDate) {
    const diffDays = Math.abs((Date.parse(latestNewsDate) - Date.parse(dateStr)) / 86400000);
    if (Number.isFinite(diffDays) && diffDays > 3) {
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = `No archived RSS headlines for ${dateStr} (live Wire Desk covers recent sessions around ${latestNewsDate}).`;
      newsEl.appendChild(note);
      return;
    }
  }

  const kwLower = (keywords || []).map((k) => String(k).toLowerCase()).filter(Boolean);
  const scored = items
    .filter((item) => isSafeHttpsUrl(item.url))
    .map((item) => {
      const hay = `${item.title} ${item.summary} ${item.category}`.toLowerCase();
      let score = item.category === "official_regulatory" ? 1 : 0;
      for (const kw of kwLower) {
        if (hay.includes(kw)) score += 3;
      }
      return { item, score };
    })
    .filter((x) => x.score > 0 || kwLower.length === 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, 2);

  if (!scored.length) return;
  const hdr = document.createElement("div");
  hdr.className = "drawer-eyebrow";
  hdr.textContent = "Related Headlines in Feed";
  newsEl.appendChild(hdr);

  const list = document.createElement("div");
  list.className = "drawer-news-list";
  for (const { item } of scored) {
    const a = document.createElement("a");
    a.className = "drawer-news-link";
    a.href = item.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = `${item.source}: ${item.title}`;
    list.appendChild(a);
  }
  newsEl.appendChild(list);
}

function fmtInr(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

function fmtSigned(v, suffix = "%") {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}${suffix}`;
}

function buildPointTelemetry(ctx, bundle, history) {
  const { daily, weekly } = bundle || {};
  const d = ctx?.datum || {};
  const lines = [];
  const keywords = ["rbi", "sebi", "nifty", "mutual fund"];
  let heading = "Point Telemetry";

  if (ctx.chartId === "trajectory" && d.slice) {
    const slice = d.slice;
    const i = d.indexPos;
    const dt = d.date;
    heading = `Historical Point · ${dt}`;
    const pVal = slice.portfolio_indexed?.[i];
    const bVal = slice.nifty50_tri_indexed?.[i];
    const dd = slice.drawdown_pct?.[i];
    const vix = slice.india_vix?.[i];
    const spread = pVal != null && bVal != null ? fmtSigned(pVal - bVal, " pts") : "—";

    lines.push(`Portfolio index ${pVal ?? "—"} vs Nifty 50 TRI ${bVal ?? "—"} (window spread ${spread}).`);
    lines.push(`Window drawdown: ${dd != null ? dd.toFixed(2) + "%" : "—"} | India VIX: ${vix != null ? vix.toFixed(2) : "unavailable"}.`);

    if (i > 0 && history?.fund_series_indexed) {
      const moves = [];
      for (const [code, arr] of Object.entries(slice.fund_series_indexed || {})) {
        const cur = arr?.[i];
        const prev = arr?.[i - 1];
        if (cur != null && prev != null && prev > 0) {
          const pct = (cur / prev - 1) * 100;
          const name = daily?.funds?.[code]?.short_name || code;
          moves.push({ name, pct });
        }
      }
      moves.sort((a, b) => b.pct - a.pct);
      if (moves.length) {
        const leader = moves[0];
        const laggard = moves[moves.length - 1];
        lines.push(`1-day NAV movers on ${dt}: Top ${leader.name} (${fmtSigned(leader.pct)}), Lagging ${laggard.name} (${fmtSigned(laggard.pct)}).`);
      }
    }
    return { heading, lines, dateStr: dt, keywords };
  }

  if (ctx.chartId === "micro_1d") {
    heading = `1-Day Attribution · ${daily?.common_amfi_date || ""}`;
    const p = daily?.portfolio || {};
    const tri = daily?.benchmarks?.nifty50_tri || {};
    const ranked = Object.values(daily?.funds || {})
      .filter((f) => f.day_inr != null)
      .sort((a, b) => Number(b.day_inr) - Number(a.day_inr));
    lines.push(`Portfolio ${fmtSigned(p.day_pct)} (${fmtInr(p.day_inr)}) vs Nifty 50 TRI ${fmtSigned(tri.day_pct)} (1D spread ${fmtSigned(tri.alpha_1d_pct)}).`);
    if (ranked.length) {
      const top = ranked[0];
      const bot = ranked[ranked.length - 1];
      lines.push(`Top rupee contributor: ${top.short_name} (${fmtSigned(top.day_pct)}, ${fmtInr(top.day_inr)}).`);
      if (bot.scheme_code !== top.scheme_code) {
        lines.push(`Biggest drag: ${bot.short_name} (${fmtSigned(bot.day_pct)}, ${fmtInr(bot.day_inr)}).`);
      }
    }
    return { heading, lines, dateStr: daily?.common_amfi_date, keywords };
  }

  if (ctx.chartId === "goal_cone" && d.goalCone) {
    heading = `36M Goal Projection · ${d.label}`;
    const target = Number(d.goalCone.target_corpus_inr || 136000);
    const val = Number(d.value || 0);
    const diff = val - target;
    const remSip = Number(d.goalCone.monthly_sip_inr || 2000) * Number(d.goalCone.horizon_months || 36);
    lines.push(`${d.label}: ${fmtInr(val)} vs target ${fmtInr(target)} (${diff >= 0 ? "+" : "-"}${fmtInr(Math.abs(diff))}).`);
    lines.push(`Remaining 36-month SIP principal = ${fmtInr(remSip)}; balance reflects current corpus (${fmtInr(d.goalCone.current_corpus_inr)}) + compounded return.`);
    return { heading, lines, dateStr: daily?.common_amfi_date, keywords: ["sip", "mutual fund", "nifty"] };
  }

  if (ctx.chartId === "risk_share" && d.riskRow) {
    heading = `Risk vs. Weight · ${d.shortName}`;
    const r = d.riskRow;
    lines.push(`Rupee Weight: ${r.weight_pct}% | Risk Share (CCR): ${r.ccr_pct}% | Annualized Vol: ${r.ann_vol_pct}%.`);
    lines.push(`Portfolio Diversification Ratio: ${d.divInfo?.diversification_ratio ?? "—"} (Portfolio Vol: ${d.divInfo?.portfolio_ann_vol_pct ?? "—"}%).`);
    return { heading, lines, dateStr: daily?.common_amfi_date, keywords: [d.shortName, "smallcap", "midcap"] };
  }

  if (ctx.chartId === "crisis_cell") {
    heading = `Crisis Correlation · ${d.rowLabel} vs ${d.colLabel}`;
    lines.push(`Correlation across ${d.downMonths ?? "—"} down Nifty 50 months: ${d.value != null ? d.value.toFixed(2) : "—"}.`);
    lines.push(d.value >= 0.75 ? "High co-movement during market drawdowns; diversification relies on weight caps rather than uncorrelated equity sleeves." : "Moderate crisis correlation provides partial cushion during Nifty sell-offs.");
    return { heading, lines, dateStr: daily?.common_amfi_date, keywords: ["nifty", "equity"] };
  }

  if (d.schemeCode) {
    const f = daily?.funds?.[d.schemeCode];
    const fq = weekly?.funds_quant?.[d.schemeCode];
    heading = f ? `${f.short_name} (${f.category})` : `Fund ${d.schemeCode}`;
    if (f) {
      lines.push(`Worth ${fmtInr(f.current)} vs ${fmtInr(f.invested)} invested (${fmtSigned(f.pnl_pct)} cumulative; Weight ${f.weight_pct?.toFixed(1) ?? "—"}%).`);
      lines.push(`1D: ${fmtSigned(f.day_pct)} | 1Y vs Category TRI: ${fmtSigned(f.alpha_1y_pct)} | Current Dip: ${f.drawdown_full_curr_pct?.toFixed(2) ?? "—"}% (Max Crash: ${f.max_dd_full_pct?.toFixed(2) ?? "—"}%).`);
      keywords.push(f.category, f.short_name.split(" ")[0]);
    }
    if (fq?.rolling_2y_sip) {
      const r2 = fq.rolling_2y_sip;
      const r3 = fq.rolling_3y_sip;
      lines.push(
        `Rolling 2Y SIP Median: ${r2.median_pct}% (${r2.pct_windows_negative}% negative)` +
          (r3 ? ` | 3Y Median: ${r3.median_pct}% (${r3.pct_windows_negative}% negative).` : " | 3Y: N/A (<3Y history).")
      );
    }
    const matchingFlags = (weekly?.structural?.qualitative_flags || []).filter((fl) => fl.scope === f?.short_name);
    for (const fl of matchingFlags) {
      lines.push(`Watch Flag (${fl.factor}): ${fl.detail}`);
    }
    const lastLot = (daily?.recent_sip_lots || []).find((l) => l.scheme_code === d.schemeCode);
    if (lastLot) {
      lines.push(`Latest SIP Lot: ${lastLot.date} · ${lastLot.units} units @ ₹${lastLot.nav} (${lastLot.provenance}).`);
    }
    return { heading, lines, dateStr: daily?.common_amfi_date, keywords };
  }

  return { heading: null, lines: [], dateStr: daily?.common_amfi_date, keywords };
}

export function openExplanation(explanationId, explanations, mode = "simple", sourceEl = null) {
  setSelectedAnchor(sourceEl);
  telemetryEl.replaceChildren();
  newsEl.replaceChildren();

  const entry = explanations?.entries?.[explanationId];
  if (!entry) {
    titleEl.textContent = "Explanation Unavailable";
    badgesEl.replaceChildren();
    renderParagraphs("No pre-baked explanation entry was found for this snapshot.");
    citationsEl.replaceChildren();
    drawerEl.classList.add("mobile-open");
    return;
  }

  titleEl.textContent = entry.title;
  badgesEl.replaceChildren();

  const modeBadge = document.createElement("span");
  modeBadge.className = "badge";
  modeBadge.textContent = entry.source_mode === "nim_grounded" ? "NIM Grounded" : "Grounded Brief";
  badgesEl.appendChild(modeBadge);

  const wcBadge = document.createElement("span");
  wcBadge.className = "badge";
  wcBadge.textContent = `${entry.word_count} words`;
  badgesEl.appendChild(wcBadge);

  if (mode === "quant" && entry.quant_summary) {
    renderParagraphs(`${entry.quant_summary}\n\n${entry.simple_essay}`);
  } else {
    renderParagraphs(entry.simple_essay);
  }

  citationsEl.replaceChildren();
  if (Array.isArray(entry.citations) && entry.citations.length > 0) {
    const label = document.createElement("strong");
    label.textContent = "Grounded Sources: ";
    citationsEl.appendChild(label);
    citationsEl.appendChild(document.createTextNode(entry.citations.join(" · ")));
  }

  drawerEl.classList.add("mobile-open");
}

export function openChartInsight(ctx, bundle, history, mode = "simple", sourceEl = null) {
  openExplanation(ctx.explanationId, bundle?.explanations, mode, sourceEl);
  const { heading, lines, dateStr, keywords } = buildPointTelemetry(ctx, bundle, history);
  if (heading && lines.length) {
    renderTelemetryBox(heading, lines);
    if (!bundle?.explanations?.entries?.[ctx.explanationId]) {
      titleEl.textContent = heading;
    }
  }
  renderRelatedNews(bundle?.news, dateStr, keywords);
}
