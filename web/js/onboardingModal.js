/**
 * Multi-User Auth (WebAuthn Passkeys + 128-bit Recovery Code + optional Google)
 * and UI-Only 4-Path Portfolio Onboarding / Editor (zero innerHTML, strict DOM APIs).
 */

import {
  loadUserPortfolio,
  logoutUser,
  passkeyLoginOptions,
  passkeyLoginVerify,
  passkeyRegisterOptions,
  passkeyRegisterVerify,
  previewImport,
  recoverWithCode,
  saveUserPortfolio,
  searchSchemes,
  triggerUserSync,
  wipeUserPortfolio,
} from "./dataClient.js";

const DRAFT_KEY = "dp_onboarding_preview_draft";
const MAX_UPLOAD_BYTES = 3_500_000;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function b64uToBuf(val) {
  const pad = "=".repeat((4 - (val.length % 4)) % 4);
  const b64 = (val + pad).replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
}

function bufToB64u(buf) {
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = String(reader.result || "");
      const idx = res.indexOf(",");
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => reject(new Error("Failed to read file"));
    reader.readAsDataURL(file);
  });
}

async function runPasskeyCreation(email, displayName, deviceName) {
  if (!window.PublicKeyCredential) {
    throw new Error("This browser does not support Passkeys (WebAuthn).");
  }
  const start = await passkeyRegisterOptions({ email, display_name: displayName });
  const opts = start.options;
  const publicKey = {
    ...opts,
    challenge: b64uToBuf(opts.challenge),
    user: { ...opts.user, id: b64uToBuf(opts.user.id) },
    excludeCredentials: (opts.excludeCredentials || []).map((c) => ({ ...c, id: b64uToBuf(c.id) })),
  };
  const cred = await navigator.credentials.create({ publicKey });
  if (!cred) throw new Error("Passkey creation was cancelled.");
  const payload = {
    id: cred.id,
    rawId: bufToB64u(cred.rawId),
    type: cred.type,
    response: {
      attestationObject: bufToB64u(cred.response.attestationObject),
      clientDataJSON: bufToB64u(cred.response.clientDataJSON),
      transports: typeof cred.response.getTransports === "function" ? cred.response.getTransports() : [],
    },
  };
  return passkeyRegisterVerify({
    challenge_id: start.challenge_id,
    credential: payload,
    device_name: deviceName || "This device",
  });
}

async function runPasskeyLogin(email) {
  if (!window.PublicKeyCredential) {
    throw new Error("This browser does not support Passkeys (WebAuthn).");
  }
  const start = await passkeyLoginOptions(email ? { email } : {});
  const opts = start.options;
  const publicKey = {
    ...opts,
    challenge: b64uToBuf(opts.challenge),
    allowCredentials: (opts.allowCredentials || []).map((c) => ({ ...c, id: b64uToBuf(c.id) })),
  };
  const cred = await navigator.credentials.get({ publicKey });
  if (!cred) throw new Error("Passkey sign-in was cancelled.");
  const payload = {
    id: cred.id,
    rawId: bufToB64u(cred.rawId),
    type: cred.type,
    response: {
      authenticatorData: bufToB64u(cred.response.authenticatorData),
      clientDataJSON: bufToB64u(cred.response.clientDataJSON),
      signature: bufToB64u(cred.response.signature),
      userHandle: cred.response.userHandle ? bufToB64u(cred.response.userHandle) : null,
    },
  };
  return passkeyLoginVerify({ challenge_id: start.challenge_id, credential: payload });
}

export function initOnboardingModal(session, onSyncComplete) {
  const modal = document.getElementById("onboarding-modal");
  const body = document.getElementById("onboarding-modal-body");
  const closeBtn = document.getElementById("onboarding-close-btn");
  if (!modal || !body) return { open: () => {} };

  let currentSession = session || { authenticated: false, providers: { passkey: true } };
  let currentConfig = null;
  let pendingLots = [];
  let activeTab = "cas";
  let pendingRecoveryCode = null;
  let lastImportWarnings = [];

  try {
    const saved = sessionStorage.getItem(DRAFT_KEY);
    if (saved) pendingLots = JSON.parse(saved);
  } catch {
    pendingLots = [];
  }

  function close() {
    modal.hidden = true;
  }

  if (closeBtn) closeBtn.addEventListener("click", close);
  modal.addEventListener("click", (ev) => {
    if (ev.target === modal) close();
  });

  function renderRecoveryBanner(container, codeText, onContinue) {
    container.replaceChildren();
    const box = el("div", "onboard-recovery-box");
    box.appendChild(el("h4", "", "Save Your 1-Time Recovery Code"));
    box.appendChild(
      el(
        "p",
        "muted",
        "If you lose this device or switch browsers without synced passkeys, this is the only way to recover your account. Store it in your password manager — it will not be shown again."
      )
    );
    box.appendChild(el("div", "onboard-code", codeText));
    const chkRow = el("label", "onboard-row");
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chkRow.append(chk, el("span", "", "I have saved my recovery code safely."));
    const nextBtn = el("button", "btn-primary", "Continue to Portfolio Setup");
    nextBtn.type = "button";
    nextBtn.disabled = true;
    chk.addEventListener("change", () => {
      nextBtn.disabled = !chk.checked;
    });
    nextBtn.addEventListener("click", onContinue);
    box.append(chkRow, nextBtn);
    container.appendChild(box);
  }

  function renderAuthGate() {
    body.replaceChildren();
    const box = el("div", "onboard-stack");
    box.appendChild(el("h3", "", "Sign in or Create Your Private Account"));
    box.appendChild(
      el(
        "p",
        "muted",
        "Use a device Passkey (Touch ID / Face ID / Windows Hello) with zero passwords or email spam. You will get a 1-time backup Recovery Code for switching devices."
      )
    );

    const statusEl = el("p", "muted", "");
    const tabs = el("div", "onboard-tabs");
    const tabBtns = [
      ["signup", "Create Account (Passkey)"],
      ["signin", "Sign In (Passkey)"],
      ["recover", "Recover Device"],
    ];
    let authMode = "signup";
    const pane = el("div", "onboard-stack");

    function paintAuthTab() {
      tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.tab === authMode));
      pane.replaceChildren();
      statusEl.textContent = "";

      if (authMode === "signup") {
        const emailIn = el("input", "onboard-input");
        emailIn.type = "email";
        emailIn.placeholder = "Your email (used as Passkey handle)";
        const nameIn = el("input", "onboard-input");
        nameIn.type = "text";
        nameIn.placeholder = "Display name (optional)";
        const btn = el("button", "btn-primary", "Create Passkey & Continue");
        btn.type = "button";
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          statusEl.textContent = "Waiting for device Passkey prompt…";
          try {
            const res = await runPasskeyCreation(emailIn.value.trim(), nameIn.value.trim(), navigator.platform || "Device");
            currentSession = {
              ...currentSession,
              authenticated: true,
              user: res.user,
              has_portfolio: false,
              has_snapshots: false,
            };
            pendingRecoveryCode = res.recovery_code || null;
            if (pendingRecoveryCode) {
              renderRecoveryBanner(body, pendingRecoveryCode, () => {
                pendingRecoveryCode = null;
                render();
              });
            } else {
              await render();
            }
          } catch (err) {
            statusEl.textContent = `Error: ${err.message}`;
          } finally {
            btn.disabled = false;
          }
        });
        pane.append(emailIn, nameIn, btn);
      } else if (authMode === "signin") {
        const emailIn = el("input", "onboard-input");
        emailIn.type = "email";
        emailIn.placeholder = "Email (optional if using saved Passkey)";
        const btn = el("button", "btn-primary", "Sign In with Passkey");
        btn.type = "button";
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          statusEl.textContent = "Checking Passkey…";
          try {
            await runPasskeyLogin(emailIn.value.trim());
            window.location.reload();
          } catch (err) {
            statusEl.textContent = `Error: ${err.message}`;
          } finally {
            btn.disabled = false;
          }
        });
        pane.append(emailIn, btn);
      } else {
        const emailIn = el("input", "onboard-input");
        emailIn.type = "email";
        emailIn.placeholder = "Account email";
        const codeIn = el("input", "onboard-input");
        codeIn.type = "text";
        codeIn.placeholder = "Backup Recovery Code (XXXX-XXXX-...)";
        const btn = el("button", "btn-primary", "Verify Code & Sign In");
        btn.type = "button";
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          statusEl.textContent = "Verifying recovery code…";
          try {
            const res = await recoverWithCode(emailIn.value.trim(), codeIn.value.trim());
            currentSession = { ...currentSession, authenticated: true, user: res.user };
            renderRecoveryBanner(body, res.new_recovery_code, () => render());
          } catch (err) {
            statusEl.textContent = `Error: ${err.message}`;
          } finally {
            btn.disabled = false;
          }
        });
        pane.append(emailIn, codeIn, btn);
      }

      if (currentSession.providers?.google) {
        const gBtn = el("a", "btn-secondary", "Continue with Google (Basic Profile)");
        gBtn.href = "/api/auth/google/start";
        pane.appendChild(gBtn);
      }
    }

    for (const [id, label] of tabBtns) {
      const b = el("button", "btn-secondary onboard-tab", label);
      b.type = "button";
      b.dataset.tab = id;
      b.addEventListener("click", () => {
        authMode = id;
        paintAuthTab();
      });
      tabs.appendChild(b);
    }

    paintAuthTab();
    box.append(tabs, pane, statusEl);
    body.appendChild(box);
  }

  async function render() {
    body.replaceChildren();
    if (!currentSession || !currentSession.authenticated) {
      renderAuthGate();
      return;
    }

    const headRow = el("div", "onboard-row");
    headRow.appendChild(el("span", "muted", `Signed in as ${currentSession.user?.email || "user"}`));
    const addPkBtn = el("button", "btn-ghost-sm", "+ Add Another Device Passkey");
    addPkBtn.type = "button";
    const pkMsg = el("span", "muted", "");
    addPkBtn.addEventListener("click", async () => {
      addPkBtn.disabled = true;
      pkMsg.textContent = "Follow browser Passkey prompt…";
      try {
        await runPasskeyCreation(currentSession.user.email, currentSession.user.name || "", "Backup device");
        pkMsg.textContent = "New device Passkey added!";
      } catch (err) {
        pkMsg.textContent = err.message;
      } finally {
        addPkBtn.disabled = false;
      }
    });
    headRow.append(addPkBtn, pkMsg);
    body.appendChild(headRow);

    if (!currentConfig) {
      try {
        const res = await loadUserPortfolio();
        currentConfig = res.config || {
          funds: [],
          goal: { target_corpus_inr: 150000, horizon_months: 36, smallcap_esg_cap_pct: 30 },
        };
      } catch {
        currentConfig = {
          funds: [],
          goal: { target_corpus_inr: 150000, horizon_months: 36, smallcap_esg_cap_pct: 30 },
        };
      }
    }
    if (!currentConfig.goal) {
      currentConfig.goal = { target_corpus_inr: 150000, horizon_months: 36, smallcap_esg_cap_pct: 30 };
    }

    // Section 1: Simple Mutual Fund Search + Clean Labeled Cards
    const impSec = el("section", "onboard-section");
    impSec.appendChild(el("h4", "", "Add Your Mutual Funds"));
    impSec.appendChild(
      el(
        "p",
        "muted",
        "Search your mutual fund below and enter the units or value shown in Groww, Coin, or Kuvera."
      )
    );

    function mergeSuggestedFunds(suggested) {
      currentConfig.funds = currentConfig.funds || [];
      for (const sf of suggested || []) {
        const pk = sf.position_key || sf.scheme_code;
        if (!currentConfig.funds.some((x) => (x.position_key || x.scheme_code) === pk)) {
          currentConfig.funds.push({ ...sf, position_key: pk });
        }
      }
      renderEditableFunds();
    }

    const sRow = el("div", "onboard-row");
    const qIn = el("input", "onboard-input");
    qIn.type = "search";
    qIn.placeholder = "Type fund name (e.g. HDFC Mid Cap, Parag Parikh)…";
    const qBtn = el("button", "btn-secondary", "Search");
    qBtn.type = "button";
    const resBox = el("div", "onboard-search-results");

    let searchTimer = null;
    async function runLiveSearch() {
      const q = qIn.value.trim();
      if (q.length < 2) {
        resBox.replaceChildren();
        return;
      }
      resBox.replaceChildren(el("p", "muted", "Searching funds…"));
      try {
        const data = await searchSchemes(q);
        resBox.replaceChildren();
        if (!(data.results || []).length) {
          resBox.appendChild(el("p", "muted", "No funds matched. Try a shorter name (e.g. 'HDFC Mid')."));
          return;
        }
        (data.results || []).slice(0, 7).forEach((item) => {
          const planBadge = item.plan && item.plan !== "Unknown" ? `${item.plan} · ${item.option || "Growth"}` : item.category;
          const pick = el("button", "onboard-pick-btn", `${item.scheme_name} [${planBadge}]`);
          pick.type = "button";
          pick.addEventListener("click", () => {
            currentConfig.funds = currentConfig.funds || [];
            const todayIso = new Date().toISOString().slice(0, 10);
            const existingCount = currentConfig.funds.filter((x) => x.scheme_code === item.scheme_code).length;
            const pk = existingCount > 0 ? `${item.scheme_code}::folio_${existingCount + 1}` : item.scheme_code;
            currentConfig.funds.push({
              position_key: pk,
              scheme_code: item.scheme_code,
              folio_ref: existingCount > 0 ? `Folio ${existingCount + 1}` : "",
              holding_mode: "soa",
              plan: item.plan || "Direct",
              option: item.option || "Growth",
              short_name: item.short_name,
              full_name: item.scheme_name,
              category: item.category,
              monthly_sip_inr: 0,
              sip_day: 5,
              active: true,
              status: "active",
              target_corpus_pct: 0,
              tri_proxy: item.tri_proxy,
              opening_snapshot: {
                units: null,
                value_inr: null,
                cost_inr: null,
                as_of_date: todayIso,
                source: "manual",
                units_estimated: false,
              },
            });
            renderEditableFunds();
            qIn.value = "";
            resBox.replaceChildren();
          });
          resBox.appendChild(pick);
        });
      } catch (err) {
        resBox.replaceChildren(el("p", "muted", err.message));
      }
    }

    qIn.addEventListener("input", () => {
      if (searchTimer) clearTimeout(searchTimer);
      if (qIn.value.trim().length < 2) {
        resBox.replaceChildren();
        return;
      }
      searchTimer = setTimeout(runLiveSearch, 320);
    });
    qIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        if (searchTimer) clearTimeout(searchTimer);
        runLiveSearch();
      }
    });
    qBtn.addEventListener("click", () => {
      if (searchTimer) clearTimeout(searchTimer);
      runLiveSearch();
    });
    sRow.append(qIn, qBtn);
    impSec.append(sRow, resBox);

    // Optional CAS PDF importer tucked cleanly behind a subtle collapsible link
    const casDetails = document.createElement("details");
    casDetails.className = "onboard-details";
    const casSummary = document.createElement("summary");
    casSummary.textContent = "Have a CAMS or KFintech CAS PDF? Upload it instead";
    casDetails.appendChild(casSummary);
    const casBox = el("div", "onboard-stack");
    const fileIn = el("input", "onboard-input");
    fileIn.type = "file";
    fileIn.accept = ".pdf";
    const pwdIn = el("input", "onboard-input");
    pwdIn.type = "password";
    pwdIn.placeholder = "PDF password (usually PAN + DOB)";
    const prevBtn = el("button", "btn-secondary", "Import CAS PDF");
    prevBtn.type = "button";
    const casMsg = el("p", "muted", "");

    prevBtn.addEventListener("click", async () => {
      const file = fileIn.files && fileIn.files[0];
      if (!file) {
        casMsg.textContent = "Choose your CAS PDF file first.";
        return;
      }
      if (file.size > MAX_UPLOAD_BYTES) {
        casMsg.textContent = "File exceeds 3.5 MB limit. Try a shorter period or enter funds above.";
        return;
      }
      prevBtn.disabled = true;
      casMsg.textContent = "Reading CAS PDF in memory…";
      try {
        const b64 = await readFileAsBase64(file);
        const res = await previewImport({ kind: "cas_pdf", pdf_base64: b64, password: pwdIn.value });
        pendingLots = res.lots || [];
        lastImportWarnings = res.warnings || [];
        sessionStorage.setItem(DRAFT_KEY, JSON.stringify(pendingLots));
        mergeSuggestedFunds(res.suggested_funds);
        casMsg.textContent = `Imported ${pendingLots.length} verified transaction(s) across ${(res.suggested_funds || []).length} fund(s). Review below and click Save.`;
        renderPreviewSummary();
      } catch (err) {
        casMsg.textContent = err.message;
      } finally {
        prevBtn.disabled = false;
      }
    });
    casBox.append(fileIn, pwdIn, prevBtn, casMsg);
    casDetails.appendChild(casBox);

    const previewSummary = el("div", "onboard-preview");
    function renderPreviewSummary() {
      previewSummary.replaceChildren();
      for (const w of lastImportWarnings) {
        previewSummary.appendChild(el("p", "muted", `Warning: ${w}`));
      }
      if (!pendingLots.length) return;
      const row = el("div", "onboard-row");
      row.appendChild(el("span", "micro-takeaway", `Preview staged: ${pendingLots.length} lot(s) ready to save.`));
      const clr = el("button", "btn-ghost-sm", "Discard Staged Lots");
      clr.type = "button";
      clr.addEventListener("click", () => {
        pendingLots = [];
        lastImportWarnings = [];
        sessionStorage.removeItem(DRAFT_KEY);
        renderPreviewSummary();
      });
      row.appendChild(clr);
      previewSummary.appendChild(row);
    }
    renderPreviewSummary();

    impSec.append(previewSummary);
    body.appendChild(impSec);

    // Section 2: Clean Labeled Fund Cards & Goal
    const editSec = el("section", "onboard-section");
    const fundsWrap = el("div", "onboard-fund-list");

    function makeLabeledField(labelText, inputEl) {
      const wrap = el("label", "onboard-field");
      wrap.appendChild(el("span", "onboard-field-lbl", labelText));
      wrap.appendChild(inputEl);
      return wrap;
    }

    function renderEditableFunds() {
      fundsWrap.replaceChildren();
      const funds = currentConfig.funds || [];
      if (!funds.length) {
        return;
      }
      funds.forEach((f, idx) => {
        const card = el("div", "onboard-fund-card");
        const cardHead = el("div", "onboard-card-head");
        const titleBox = el("div", "", "");
        const planTag = f.plan && f.plan !== "Unknown" ? `${f.plan} · ${f.option || "Growth"}` : (f.category || "Equity");
        const folioTag = f.folio_ref ? ` · ${f.folio_ref}` : "";
        titleBox.appendChild(el("div", "onboard-fund-name", `${f.full_name || f.short_name || f.scheme_code}`));
        titleBox.appendChild(el("div", "muted", `${planTag}${folioTag}`));

        const rmBtn = el("button", "btn-ghost-sm", "Remove");
        rmBtn.type = "button";
        rmBtn.addEventListener("click", () => {
          currentConfig.funds.splice(idx, 1);
          renderEditableFunds();
        });
        cardHead.append(titleBox, rmBtn);

        if (!f.opening_snapshot) {
          f.opening_snapshot = {
            units: null,
            value_inr: null,
            cost_inr: null,
            as_of_date: new Date().toISOString().slice(0, 10),
            source: "manual",
            units_estimated: false,
          };
        }
        const snap = f.opening_snapshot;

        const unitsIn = el("input", "onboard-input-sm");
        unitsIn.type = "number";
        unitsIn.min = "0";
        unitsIn.step = "0.0001";
        unitsIn.placeholder = "e.g. 45.1200";
        unitsIn.value = snap.units != null ? String(snap.units) : "";
        unitsIn.addEventListener("input", () => {
          snap.units = unitsIn.value.trim() ? Math.max(0, Number(unitsIn.value)) : null;
          snap.units_estimated = false;
        });

        const valIn = el("input", "onboard-input-sm");
        valIn.type = "number";
        valIn.min = "0";
        valIn.step = "100";
        valIn.placeholder = "e.g. 17267 (if no units)";
        valIn.value = snap.value_inr != null ? String(snap.value_inr) : "";
        valIn.addEventListener("input", () => {
          snap.value_inr = valIn.value.trim() ? Math.max(0, Number(valIn.value)) : null;
        });

        const costIn = el("input", "onboard-input-sm");
        costIn.type = "number";
        costIn.min = "0";
        costIn.step = "100";
        costIn.placeholder = "e.g. 16199 (optional)";
        costIn.value = snap.cost_inr != null ? String(snap.cost_inr) : "";
        costIn.addEventListener("input", () => {
          snap.cost_inr = costIn.value.trim() ? Math.max(0, Number(costIn.value)) : null;
        });

        const sipIn = el("input", "onboard-input-sm");
        sipIn.type = "number";
        sipIn.min = "0";
        sipIn.step = "100";
        sipIn.placeholder = "e.g. 1000 (optional)";
        sipIn.value = f.monthly_sip_inr ? String(f.monthly_sip_inr) : "";
        sipIn.addEventListener("input", () => {
          f.monthly_sip_inr = Math.max(0, Number(sipIn.value || 0));
        });

        const grid = el("div", "onboard-fields-grid");
        grid.append(
          makeLabeledField("Current Units (preferred)", unitsIn),
          makeLabeledField("Current Value ₹ (if no units)", valIn),
          makeLabeledField("Amount You Put In ₹ (optional)", costIn),
          makeLabeledField("Monthly SIP ₹ (optional)", sipIn)
        );

        const more = document.createElement("details");
        more.className = "onboard-details-sm";
        const moreSum = document.createElement("summary");
        moreSum.textContent = "More options (SIP day, balance date, folio)";
        more.appendChild(moreSum);
        const moreGrid = el("div", "onboard-fields-grid");

        const dayIn = el("input", "onboard-input-sm");
        dayIn.type = "number";
        dayIn.min = "1";
        dayIn.max = "28";
        dayIn.value = String(f.sip_day ?? 5);
        dayIn.addEventListener("input", () => {
          f.sip_day = Math.max(1, Math.min(28, Number(dayIn.value || 5)));
        });

        const asOfIn = el("input", "onboard-input-sm");
        asOfIn.type = "date";
        asOfIn.value = snap.as_of_date || new Date().toISOString().slice(0, 10);
        asOfIn.addEventListener("change", () => {
          snap.as_of_date = asOfIn.value;
        });

        const folioIn = el("input", "onboard-input-sm");
        folioIn.type = "text";
        folioIn.placeholder = "e.g. Demat or 1234";
        folioIn.value = f.folio_ref || "";
        folioIn.addEventListener("input", () => {
          f.folio_ref = folioIn.value.trim();
        });

        moreGrid.append(
          makeLabeledField("SIP Day of Month (1–28)", dayIn),
          makeLabeledField("Balance As-Of Date", asOfIn),
          makeLabeledField("Folio / Label (optional)", folioIn)
        );
        more.appendChild(moreGrid);

        card.append(cardHead, grid, more);
        fundsWrap.appendChild(card);
      });

      const addMoreBtn = el("button", "btn-ghost-sm", "+ Add another mutual fund");
      addMoreBtn.type = "button";
      addMoreBtn.addEventListener("click", () => qIn.focus());
      fundsWrap.appendChild(addMoreBtn);
    }
    renderEditableFunds();

    const goalRow = el("div", "onboard-fields-grid");
    const targetIn = el("input", "onboard-input");
    targetIn.type = "number";
    targetIn.min = "1000";
    targetIn.step = "5000";
    targetIn.value = String(currentConfig.goal.target_corpus_inr || 150000);
    targetIn.addEventListener("input", () => {
      currentConfig.goal.target_corpus_inr = Number(targetIn.value || 150000);
    });

    const horizonIn = el("input", "onboard-input");
    horizonIn.type = "number";
    horizonIn.min = "6";
    horizonIn.max = "360";
    horizonIn.value = String(currentConfig.goal.horizon_months || 36);
    horizonIn.addEventListener("input", () => {
      currentConfig.goal.horizon_months = Number(horizonIn.value || 36);
    });

    goalRow.append(makeLabeledField("Target Goal (₹)", targetIn), makeLabeledField("Timeframe (Months)", horizonIn));
    editSec.append(fundsWrap, goalRow, casDetails);
    body.appendChild(editSec);

    // Section 3: Save & Account Actions
    const actSec = el("section", "onboard-section");
    const actRow = el("div", "onboard-row");
    const syncBtn = el("button", "btn-primary", "Save & Show My Dashboard");
    syncBtn.type = "button";
    const statusOut = el("p", "muted", "");
    statusOut.setAttribute("aria-live", "polite");

    syncBtn.addEventListener("click", async () => {
      if (!(currentConfig.funds || []).length) {
        statusOut.textContent = "Add or import at least one mutual fund before saving.";
        return;
      }
      syncBtn.disabled = true;
      statusOut.textContent = "Saving portfolio & validating lots…";
      try {
        await saveUserPortfolio({
          funds: currentConfig.funds,
          goal: currentConfig.goal,
          lots: pendingLots,
          replace: pendingLots.length > 0 || !currentSession.has_portfolio,
        });
        pendingLots = [];
        sessionStorage.removeItem(DRAFT_KEY);
        statusOut.textContent = "Computing AMFI NAVs, rolling XIRR & Advisor Lens insights…";
        await triggerUserSync("weekly");
        statusOut.textContent = "All insights ready! Loading your dashboard…";
        close();
        if (onSyncComplete) await onSyncComplete();
      } catch (err) {
        statusOut.textContent = `Error: ${err.message}`;
      } finally {
        syncBtn.disabled = false;
      }
    });

    const signOutBtn = el("button", "btn-ghost-sm", "Sign Out");
    signOutBtn.type = "button";
    signOutBtn.addEventListener("click", async () => {
      await logoutUser();
      window.location.reload();
    });

    const wipeBtn = el("button", "btn-danger-sm", "Wipe All My Data");
    wipeBtn.type = "button";
    let wipeArmed = false;
    wipeBtn.addEventListener("click", async () => {
      if (!wipeArmed) {
        wipeArmed = true;
        wipeBtn.textContent = "Confirm Wipe Forever?";
        return;
      }
      wipeBtn.disabled = true;
      await wipeUserPortfolio(true);
      sessionStorage.removeItem(DRAFT_KEY);
      window.location.reload();
    });

    actRow.append(syncBtn, signOutBtn, wipeBtn);
    actSec.append(actRow, statusOut);
    body.appendChild(actSec);
  }

  return {
    open: async () => {
      modal.hidden = false;
      await render();
    },
  };
}
