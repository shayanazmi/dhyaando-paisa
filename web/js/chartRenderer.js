/**
 * Chart.js Canvas trajectory + 36M Goal Cone charts & Crisis Correlation grid.
 */

let trajectoryChart = null;
let goalConeChart = null;

function sliceByRange(history, rangeKey) {
  const n = history.dates.length;
  const approxDays = { "6M": 130, "1Y": 255, "3Y": 765, "5Y": n }[rangeKey] ?? n;
  const start = Math.max(0, n - approxDays);
  const dates = history.dates.slice(start);

  const rebase = (arr) => {
    const sub = arr.slice(start);
    const first = sub.find((v) => v != null && v > 0);
    if (!first) return sub;
    return sub.map((v) => (v != null ? Number(((v / first) * 100).toFixed(2)) : null));
  };

  return {
    dates,
    portfolio_indexed: rebase(history.portfolio_indexed),
    nifty50_tri_indexed: rebase(history.nifty50_tri_indexed),
    drawdown_pct: history.drawdown_pct.slice(start),
    india_vix: history.india_vix.slice(start),
  };
}

export function renderTrajectoryChart(history, rangeKey, onDateClick) {
  const canvas = document.getElementById("trajectory-chart");
  if (!canvas || !window.Chart) return;
  const slice = sliceByRange(history, rangeKey);

  if (trajectoryChart) {
    trajectoryChart.destroy();
  }

  trajectoryChart = new window.Chart(canvas.getContext("2d"), {
    type: "line",
    data: {
      labels: slice.dates,
      datasets: [
        {
          label: "DhyaanDo Paisa Portfolio (Rebased 100)",
          data: slice.portfolio_indexed,
          borderColor: "#1e6b52",
          backgroundColor: "rgba(30, 107, 82, 0.08)",
          borderWidth: 2.2,
          pointRadius: 0,
          pointHoverRadius: 5,
          tension: 0.15,
          fill: true,
        },
        {
          label: "Nifty 50 TRI Proxy (Rebased 100)",
          data: slice.nifty50_tri_indexed,
          borderColor: "#5a6470",
          borderDash: [5, 4],
          borderWidth: 1.6,
          pointRadius: 0,
          pointHoverRadius: 4,
          tension: 0.15,
          fill: false,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      onClick: (_evt, elements) => {
        if (elements && elements.length > 0 && onDateClick) {
          const idx = elements[0].index;
          onDateClick(slice.dates[idx], slice, idx);
        }
      },
      plugins: {
        legend: { position: "top", labels: { boxWidth: 12, font: { size: 12 } } },
      },
      scales: {
        x: { ticks: { maxTicksLimit: 7, font: { size: 11 } }, grid: { display: false } },
        y: { ticks: { font: { size: 11 } }, grid: { color: "#ece8df" } },
      },
    },
  });
}

export function renderGoalConeChart(goalCone) {
  const canvas = document.getElementById("goal-cone-chart");
  if (!canvas || !window.Chart || !goalCone?.bootstrap) return;
  const boot = goalCone.bootstrap;
  const target = goalCone.target_corpus_inr;

  if (goalConeChart) {
    goalConeChart.destroy();
  }

  goalConeChart = new window.Chart(canvas.getContext("2d"), {
    type: "bar",
    data: {
      labels: ["P10 Tail", "P25 Cautious", "Median (P50)", "P75 Strong", "P90 Upside", "Goal Target"],
      datasets: [
        {
          label: "Projected 36M Corpus (INR)",
          data: [boot.p10_inr, boot.p25_inr, boot.median_inr, boot.p75_inr, boot.p90_inr, target],
          backgroundColor: ["#d6d0c4", "#9bb5a8", "#1e6b52", "#478f76", "#8ab9a8", "#2c4a6e"],
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { grid: { display: false }, ticks: { font: { size: 11 } } },
        y: {
          grid: { color: "#ece8df" },
          ticks: {
            font: { size: 11 },
            callback: (v) => `Rs.${(Number(v) / 1000).toFixed(0)}k`,
          },
        },
      },
    },
  });
}
