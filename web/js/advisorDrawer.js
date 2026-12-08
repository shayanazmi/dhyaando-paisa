/**
 * Sticky right-rail / mobile bottom-sheet Advisor Lens drawer.
 * Strictly renders plain text via textContent to guarantee zero XSS exposure.
 */

const drawerEl = document.getElementById("advisor-drawer");
const titleEl = document.getElementById("drawer-title");
const badgesEl = document.getElementById("drawer-badges");
const bodyEl = document.getElementById("drawer-body");
const citationsEl = document.getElementById("drawer-citations");
const closeBtn = document.getElementById("drawer-close-btn");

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

export function openExplanation(explanationId, explanations, mode = "simple") {
  const entry = explanations?.entries?.[explanationId];
  if (!entry) return;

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

export function openHistoricalDateInspect(dateStr, historySlice, indexPos) {
  const pVal = historySlice.portfolio_indexed[indexPos];
  const bVal = historySlice.nifty50_tri_indexed[indexPos];
  const dd = historySlice.drawdown_pct[indexPos];
  const vix = historySlice.india_vix[indexPos];

  titleEl.textContent = `Historical Snapshot · ${dateStr}`;
  badgesEl.replaceChildren();

  const b = document.createElement("span");
  b.className = "badge";
  b.textContent = "Deterministic Date Readout";
  badgesEl.appendChild(b);

  const spread = pVal != null && bVal != null ? (pVal - bVal).toFixed(2) : "—";
  const text = [
    `On ${dateStr}, your rebased portfolio index stood at ${pVal ?? "—"} against the Nifty 50 TRI proxy at ${bVal ?? "—"} (cumulative spread ${spread} points from window start).`,
    `At that point in the cycle, portfolio drawdown from its running window peak stood at ${dd != null ? dd.toFixed(2) + "%" : "—"}, with India VIX reading ${vix != null ? vix.toFixed(2) : "unavailable"}.`,
    `Clicking any un-annotated date uses pre-computed daily AMFI & VIX history locally in your browser with zero external API calls.`,
  ].join("\n\n");

  renderParagraphs(text);
  citationsEl.replaceChildren();
  citationsEl.textContent = `AMFI EOD History & Yahoo Finance VIX · ${dateStr}`;
  drawerEl.classList.add("mobile-open");
}
