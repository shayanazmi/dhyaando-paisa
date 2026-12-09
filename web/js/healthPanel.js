/**
 * Renders the top Data Health badge, >100d stale metadata warning, and Data Health inspection modal.
 */

export function initHealthPanel(health) {
  const pillBtn = document.getElementById("health-toggle-btn");
  const pillLabel = document.getElementById("health-pill-label");
  const bannerFreshness = document.getElementById("meta-freshness-banner");
  const modal = document.getElementById("health-modal");
  const modalBody = document.getElementById("health-modal-body");
  const closeBtn = document.getElementById("health-close-btn");

  const stale = Boolean(health?.qual_meta_freshness?.is_stale);
  const ageDays = health?.qual_meta_freshness?.age_days ?? 0;
  const degraded = health?.overall_status !== "healthy";

  if (stale || degraded) {
    pillBtn.classList.add(stale ? "stale" : "degraded");
  }
  pillLabel.textContent = stale
    ? `Health · Metadata >100d`
    : degraded
      ? "Health · Degraded"
      : "Health · Healthy";

  bannerFreshness.textContent = stale
    ? `⚠ Qualitative Metadata ${ageDays}d old (>100d)`
    : `Metadata updated ${ageDays}d ago`;
  if (stale) bannerFreshness.classList.add("stale");

  const renderModal = () => {
    modalBody.replaceChildren();

    const pTitle = document.createElement("p");
    pTitle.textContent = `Overall status: ${health.overall_status} | Generated: ${health.generated_at_utc}`;
    modalBody.appendChild(pTitle);

    const qMeta = document.createElement("p");
    qMeta.textContent = `Qualitative Metadata (config/qual_meta.json): updated ${health.qual_meta_freshness.metadata_updated_at} (${ageDays} days old, threshold ${health.qual_meta_freshness.stale_threshold_days} days).`;
    modalBody.appendChild(qMeta);

    const tbl = document.createElement("table");
    tbl.className = "data-table";
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    for (const h of ["Provider", "Status", "Notes"]) {
      const th = document.createElement("th");
      th.textContent = h;
      hr.appendChild(th);
    }
    thead.appendChild(hr);
    tbl.appendChild(thead);

    const tbody = document.createElement("tbody");
    for (const [name, info] of Object.entries(health.providers || {})) {
      const tr = document.createElement("tr");
      const c1 = document.createElement("td");
      c1.textContent = name.toUpperCase();
      const c2 = document.createElement("td");
      c2.textContent = info.status || "unknown";
      const c3 = document.createElement("td");
      c3.textContent =
        name === "amfi"
          ? `${info.schemes_loaded}/${info.schemes_requested} schemes`
          : name === "rss"
            ? `${info.items_kept} items (${(info.feeds_failed || []).length} failed)`
            : name === "nvidia_nim"
              ? `model: ${info.model || "nemotron-3.5-lightning-30b-a3b"} (grounded: ${info.nim_grounded_count}, fallback: ${info.fallback_count})`
              : `${(info.tickers_loaded || []).join(", ")}`;
      tr.append(c1, c2, c3);
      tbody.appendChild(tr);
    }
    tbl.appendChild(tbody);
    modalBody.appendChild(tbl);

    const bm = health.bundle_metrics || {};
    const sizeP = document.createElement("p");
    sizeP.className = "muted";
    sizeP.textContent = `Initial bundle: ${bm.initial_bundle_gzip_kb ?? "—"} KB gzipped (cap 250 KB) | History series: ${bm.history_raw_kb ?? "—"} KB raw (cap 1536 KB).`;
    modalBody.appendChild(sizeP);
  };

  pillBtn.addEventListener("click", () => {
    renderModal();
    modal.hidden = false;
    pillBtn.setAttribute("aria-expanded", "true");
  });

  closeBtn.addEventListener("click", () => {
    modal.hidden = true;
    pillBtn.setAttribute("aria-expanded", "false");
  });

  modal.addEventListener("click", (evt) => {
    if (evt.target === modal) {
      modal.hidden = true;
      pillBtn.setAttribute("aria-expanded", "false");
    }
  });
}
