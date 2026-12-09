/**
 * Capped Chart.js Canvas renderers (2 Daily + 3 Weekly) with safe destroy/resize lifecycle
 * and deterministic ClickContext emission for Advisor Lens.
 */

const chartRegistry = {};

function destroyChart(key) {
  if (chartRegistry[key]) {
    chartRegistry[key].destroy();
    delete chartRegistry[key];
  }
}

function sliceByRange(history, rangeKey) {
  const dates = history?.dates || [];
  const n = dates.length;
  const approxDays = { "6M": 130, "1Y": 255, "3Y": 765, "5Y": n }[rangeKey] ?? n;
  const start = Math.max(0, n - approxDays);

  const rebase = (arr = []) => {
    const sub = arr.slice(start);
    const first = sub.find((v) => v != null && v > 0);
    if (!first) return sub;
    return sub.map((v) => (v != null ? Number(((v / first) * 100).toFixed(2)) : null));
  };

  const fundSub = {};
  for (const [code, arr] of Object.entries(history?.fund_series_indexed || {})) {
    fundSub[code] = (arr || []).slice(start);
  }

  return {
    dates: dates.slice(start),
    portfolio_indexed: rebase(history.portfolio_indexed),
    nifty50_tri_indexed: rebase(history.nifty50_tri_indexed),
    drawdown_pct: (history.drawdown_pct || []).slice(start),
    india_vix: (history.india_vix || []).slice(start),
    fund_series_indexed: fundSub,
  };
}

export function renderMicro1yChart(funds, onBarClick) {
  const canvas = document.getElementById("micro-1y-chart");
  if (!canvas || !window.Chart) return;
  destroyChart("micro1y");

  const entries = Object.entries(funds || {});
  const labels = entries.map(([, f]) => f.short_name.replace("ICICI ", "ICICI ").replace(" Small Cap", " SC"));
  const fundVals = entries.map(([, f]) => (f.ret_1y_pct != null ? Number(f.ret_1y_pct) : 0));
  const triVals = entries.map(([, f]) => (f.tri_1y_pct != null ? Number(f.tri_1y_pct) : 0));

  chartRegistry.micro1y = new window.Chart(canvas.getContext("2d"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Fund 1Y %",
          data: fundVals,
          backgroundColor: fundVals.map((v) => (v >= 0 ? "#0FBF8A" : "#FF5A4E")),
          borderRadius: 4,
        },
        {
          label: "Category TRI %",
          data: triVals,
          backgroundColor: "#CFC8B8",
          borderRadius: 4,
        },
      ],
    },
    options: {
      indexAxis: "y",
      responsive: true,
      maintainAspectRatio: false,
      onClick: (evt, _els, chart) => {
        const hits = chart.getElementsAtEventForMode(evt, "nearest", { intersect: false }, true);
        if (!hits.length || !onBarClick) return;
        const idx = hits[0].index;
        const [code, f] = entries[idx] || [];
        if (code) {
          onBarClick({
            chartId: "micro_1y",
            explanationId: `exp_fund_${code}`,
            datum: { schemeCode: code, shortName: f.short_name, ret1y: f.ret_1y_pct, tri1y: f.tri_1y_pct },
          });
        }
      },
      plugins: {
        legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 12 } } },
      },
      scales: {
        x: { grid: { color: "#F0ECE2" }, ticks: { font: { size: 11.5 }, callback: (v) => `${v}%` } },
        y: { grid: { display: false }, ticks: { font: { size: 12 } } },
      },
    },
  });
}

export function renderTrajectoryChart(history, rangeKey, trajectoryMode, onDateClick) {
  const canvas = document.getElementById("trajectory-chart");
  if (!canvas || !window.Chart || !history?.dates?.length) return;
  const slice = sliceByRange(history, rangeKey);
  destroyChart("trajectory");

  const isDrawdown = trajectoryMode === "drawdown";
  const datasets = isDrawdown
    ? [
        {
          label: "Portfolio Drawdown (%)",
          data: slice.drawdown_pct,
          borderColor: "#FF5A4E",
          backgroundColor: "rgba(255, 90, 78, 0.14)",
          borderWidth: 2,
          pointRadius: 0,
          pointHoverRadius: 5,
          tension: 0.15,
          fill: true,
          yAxisID: "y",
        },
        {
          label: "India VIX",
          data: slice.india_vix,
          borderColor: "#FFB800",
          borderWidth: 1.5,
          pointRadius: 0,
          pointHoverRadius: 4,
          tension: 0.15,
          fill: false,
          yAxisID: "y1",
        },
      ]
    : [
        {
          label: "DhyaanDo Paisa Portfolio (Rebased 100)",
          data: slice.portfolio_indexed,
          borderColor: "#3B4BFF",
          backgroundColor: "rgba(59, 75, 255, 0.08)",
          borderWidth: 2.3,
          pointRadius: 0,
          pointHoverRadius: 5,
          tension: 0.15,
          fill: true,
        },
        {
          label: "Nifty 50 TRI Proxy (Rebased 100)",
          data: slice.nifty50_tri_indexed,
          borderColor: "#5B6470",
          borderDash: [5, 4],
          borderWidth: 1.7,
          pointRadius: 0,
          pointHoverRadius: 4,
          tension: 0.15,
          fill: false,
        },
      ];

  const scales = isDrawdown
    ? {
        x: { ticks: { maxTicksLimit: 7, font: { size: 11 } }, grid: { display: false } },
        y: {
          position: "left",
          ticks: { font: { size: 11 }, callback: (v) => `${v}%` },
          grid: { color: "#F0ECE2" },
        },
        y1: {
          position: "right",
          grid: { display: false },
          ticks: { font: { size: 11 } },
          title: { display: true, text: "India VIX", font: { size: 10 } },
        },
      }
    : {
        x: { ticks: { maxTicksLimit: 7, font: { size: 11 } }, grid: { display: false } },
        y: { ticks: { font: { size: 11 } }, grid: { color: "#F0ECE2" } },
      };

  chartRegistry.trajectory = new window.Chart(canvas.getContext("2d"), {
    type: "line",
    data: { labels: slice.dates, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      onClick: (evt, _els, chart) => {
        const hits = chart.getElementsAtEventForMode(evt, "index", { intersect: false }, true);
        if (hits && hits.length > 0 && onDateClick) {
          const idx = hits[0].index;
          onDateClick({
            chartId: "trajectory",
            explanationId: isDrawdown ? "exp_drawdown_regime" : "exp_daily_move",
            datum: { date: slice.dates[idx], indexPos: idx, slice, trajectoryMode },
          });
        }
      },
      plugins: {
        legend: { position: "top", labels: { boxWidth: 12, font: { size: 12 } } },
      },
      scales,
    },
  });
}

export function renderGoalConeChart(goalCone, onBarClick) {
  const canvas = document.getElementById("goal-cone-chart");
  if (!canvas || !window.Chart || !goalCone?.bootstrap) return;
  const boot = goalCone.bootstrap;
  const target = goalCone.target_corpus_inr;
  destroyChart("goalCone");

  const labels = ["P10 Tail", "P25", "Median (P50)", "P75", "P90", "Target"];
  const vals = [boot.p10_inr, boot.p25_inr, boot.median_inr, boot.p75_inr, boot.p90_inr, target];

  chartRegistry.goalCone = new window.Chart(canvas.getContext("2d"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Projected 36M Corpus (INR)",
          data: vals,
          backgroundColor: ["#CFC8B8", "#9FE7CE", "#0FBF8A", "#5ED6AE", "#B4EBD7", "#3B4BFF"],
          borderRadius: 8,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      onClick: (evt, _els, chart) => {
        const hits = chart.getElementsAtEventForMode(evt, "nearest", { intersect: true }, true);
        if (!hits.length || !onBarClick) return;
        const idx = hits[0].index;
        onBarClick({
          chartId: "goal_cone",
          explanationId: "exp_goal_cone",
          datum: { label: labels[idx], value: vals[idx], goalCone },
        });
      },
      plugins: { legend: { display: false } },
      scales: {
        x: { grid: { display: false }, ticks: { font: { size: 12 }, maxRotation: 0, minRotation: 0 } },
        y: {
          grid: { color: "#F0ECE2" },
          ticks: {
            font: { size: 12 },
            callback: (v) => `₹${(Number(v) / 1000).toFixed(0)}k`,
          },
        },
      },
    },
  });
}

export function renderRiskShareChart(divInfo, onBarClick) {
  const canvas = document.getElementById("risk-share-chart");
  if (!canvas || !window.Chart) return;
  const rows = divInfo?.risk_contributions || [];
  if (!rows.length) return;
  destroyChart("riskShare");

  const labels = rows.map((r) => r.short_name);
  chartRegistry.riskShare = new window.Chart(canvas.getContext("2d"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Rupee Weight %",
          data: rows.map((r) => r.weight_pct ?? 0),
          backgroundColor: "#CFC8B8",
          borderRadius: 5,
        },
        {
          label: "Risk Share (CCR %)",
          data: rows.map((r) => r.ccr_pct ?? 0),
          backgroundColor: "#3B4BFF",
          borderRadius: 5,
        },
      ],
    },
    options: {
      indexAxis: "y",
      responsive: true,
      maintainAspectRatio: false,
      onClick: (evt, _els, chart) => {
        const hits = chart.getElementsAtEventForMode(evt, "nearest", { intersect: false }, true);
        if (!hits.length || !onBarClick) return;
        const row = rows[hits[0].index];
        if (row) {
          onBarClick({
            chartId: "risk_share",
            explanationId: "exp_diversification",
            datum: { schemeCode: row.scheme_code, shortName: row.short_name, riskRow: row, divInfo },
          });
        }
      },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 12 } } } },
      scales: {
        x: { grid: { color: "#F0ECE2" }, ticks: { font: { size: 11.5 }, callback: (v) => `${v}%` } },
        y: { grid: { display: false }, ticks: { font: { size: 12 } } },
      },
    },
  });
}

export function renderRollingSipChart(fundsQuant, onBarClick) {
  const canvas = document.getElementById("rolling-sip-chart");
  if (!canvas || !window.Chart) return;
  const entries = Object.entries(fundsQuant || {}).filter(([, fq]) => fq.rolling_2y_sip || fq.rolling_3y_sip);
  if (!entries.length) return;
  destroyChart("rollingSip");

  const labels = entries.map(([, fq]) => fq.short_name);
  const data2y = entries.map(([, fq]) => {
    const r = fq.rolling_2y_sip;
    return r && r.p25_pct != null && r.p75_pct != null ? [r.p25_pct, r.p75_pct] : null;
  });
  const data3y = entries.map(([, fq]) => {
    const r = fq.rolling_3y_sip;
    return r && r.p25_pct != null && r.p75_pct != null ? [r.p25_pct, r.p75_pct] : null;
  });

  chartRegistry.rollingSip = new window.Chart(canvas.getContext("2d"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "2Y SIP P25–P75 XIRR %",
          data: data2y,
          backgroundColor: "rgba(255, 184, 0, 0.78)",
          borderRadius: 6,
          borderSkipped: false,
        },
        {
          label: "3Y SIP P25–P75 XIRR %",
          data: data3y,
          backgroundColor: "rgba(15, 191, 138, 0.85)",
          borderRadius: 6,
          borderSkipped: false,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      onClick: (evt, _els, chart) => {
        const hits = chart.getElementsAtEventForMode(evt, "nearest", { intersect: false }, true);
        if (!hits.length || !onBarClick) return;
        const [code, fq] = entries[hits[0].index] || [];
        if (code) {
          onBarClick({
            chartId: "rolling_sip",
            explanationId: `exp_fund_${code}`,
            datum: { schemeCode: code, shortName: fq.short_name, quant: fq },
          });
        }
      },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 12 } } } },
      scales: {
        x: { grid: { display: false }, ticks: { font: { size: 12 }, maxRotation: 0 } },
        y: { grid: { color: "#F0ECE2" }, ticks: { font: { size: 12 }, callback: (v) => `${v}%` } },
      },
    },
  });
}
