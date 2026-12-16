/**
 * Multi-user Data & Auth Client: loads authenticated user's /api/data snapshots when available,
 * falling back cleanly to static Demo Mode JSON (data/v1 or ../data/v1).
 */

let resolvedBase = null;

async function apiJson(url, options = {}) {
  const resp = await fetch(url, { cache: "no-store", ...options });
  let data = {};
  try {
    data = await resp.json();
  } catch {
    data = {};
  }
  if (!resp.ok) {
    const err = new Error(data.error_detail || data.error || `Request failed (${resp.status})`);
    err.code = data.error_code || "API_ERROR";
    err.status = resp.status;
    throw err;
  }
  return data;
}

async function fetchStaticJson(filename) {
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

async function fetchApiSnapshot(kind) {
  try {
    const resp = await fetch(`/api/data?kind=${encodeURIComponent(kind)}`, { cache: "no-store" });
    if (!resp.ok) return null;
    return await resp.json();
  } catch {
    return null;
  }
}

export async function getSessionStatus() {
  try {
    const resp = await fetch("/api/auth/me", { cache: "no-store" });
    if (!resp.ok) return { authenticated: false, providers: { passkey: true, recovery_code: true, google: false, gmail: false } };
    return await resp.json();
  } catch {
    return { authenticated: false, providers: { passkey: true, recovery_code: true, google: false, gmail: false } };
  }
}

export async function loadInitialBundle() {
  const session = await getSessionStatus();
  if (session.authenticated && session.has_snapshots) {
    const [daily, weekly, news, explanations, health] = await Promise.all([
      fetchApiSnapshot("daily_pulse"),
      fetchApiSnapshot("weekly_deepdive"),
      fetchApiSnapshot("news"),
      fetchApiSnapshot("explanations"),
      fetchApiSnapshot("health"),
    ]);
    if (daily && weekly && news && explanations && health) {
      return { daily, weekly, news, explanations, health, session, isDemo: false, needsSetup: false };
    }
  }

  const [daily, weekly, news, explanations, health] = await Promise.all([
    fetchStaticJson("daily_pulse.json"),
    fetchStaticJson("weekly_deepdive.json"),
    fetchStaticJson("news.json"),
    fetchStaticJson("explanations.json"),
    fetchStaticJson("health.json"),
  ]);
  return {
    daily,
    weekly,
    news,
    explanations,
    health,
    session,
    isDemo: true,
    needsSetup: Boolean(session.authenticated && !session.has_snapshots),
  };
}

export async function loadHistorySeries(isDemo = true) {
  if (!isDemo) {
    const apiData = await fetchApiSnapshot("history_series");
    if (apiData) return apiData;
  }
  return fetchStaticJson("history_series.json");
}

export async function searchSchemes(query) {
  return apiJson(`/api/schemes/search?q=${encodeURIComponent(query)}`);
}

export async function loadUserPortfolio() {
  return apiJson("/api/portfolio");
}

export async function saveUserPortfolio(payload) {
  return apiJson("/api/portfolio", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function wipeUserPortfolio(deleteAccount = false) {
  return apiJson("/api/portfolio", {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ delete_account: Boolean(deleteAccount) }),
  });
}

export async function previewImport(payload) {
  return apiJson("/api/import/cas", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function triggerUserSync(mode = "weekly") {
  return apiJson("/api/sync", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  });
}

export async function passkeyRegisterOptions(payload) {
  return apiJson("/api/auth/passkey/register_options", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function passkeyRegisterVerify(payload) {
  return apiJson("/api/auth/passkey/register_verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function passkeyLoginOptions(payload = {}) {
  return apiJson("/api/auth/passkey/login_options", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function passkeyLoginVerify(payload) {
  return apiJson("/api/auth/passkey/login_verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function recoverWithCode(email, recoveryCode) {
  return apiJson("/api/auth/recover", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, recovery_code: recoveryCode }),
  });
}

export async function logoutUser() {
  await fetch("/api/auth/logout", { method: "POST" });
}

export async function addPortfolioTransaction(payload) {
  return apiJson("/api/portfolio/transactions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function reconcilePortfolioBalance(payload) {
  return apiJson("/api/portfolio/reconcile", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function updateSipReminder(payload) {
  return apiJson("/api/portfolio/reminder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
