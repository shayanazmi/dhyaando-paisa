/**
 * Fetches static JSON snapshots with clean fallback between root GitHub Pages (_site/data/v1)
 * and direct local preview from repo/web/ (../data/v1).
 */

let resolvedBase = null;

async function fetchJson(filename) {
  const candidates = resolvedBase
    ? [`${resolvedBase}/${filename}`]
    : [`data/v1/${filename}`, `../data/v1/${filename}`];

  for (const url of candidates) {
    try {
      const resp = await fetch(url, { cache: "no-store" });
      if (!resp.ok) continue;
      if (!resolvedBase) {
        resolvedBase = url.startsWith("..") ? "../data/v1" : "data/v1";
      }
      return await resp.json();
    } catch {
      // Try next base path
    }
  }
  throw new Error(`Unable to load ${filename} from data/v1`);
}

export async function loadInitialBundle() {
  const [daily, weekly, news, explanations, health] = await Promise.all([
    fetchJson("daily_pulse.json"),
    fetchJson("weekly_deepdive.json"),
    fetchJson("news.json"),
    fetchJson("explanations.json"),
    fetchJson("health.json"),
  ]);
  return { daily, weekly, news, explanations, health };
}

export async function loadHistorySeries() {
  return fetchJson("history_series.json");
}
