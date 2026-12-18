// API & SEC Settings modal: local `.env` / `config.local.yaml` mode + static GitHub Pages BYOK mode.

import { esc } from "./app.js";

const LS_EMAIL = "glaza_byok_sec_email";
const LS_GEM_KEY = "glaza_byok_gemini_key";
const LS_OAI_KEY = "glaza_byok_openai_key";

let bound = false;
let isLocalMode = false;

function lsGet(k) {
  try { return localStorage.getItem(k) || ""; } catch { return ""; }
}
function lsSet(k, v) {
  try {
    if (v) localStorage.setItem(k, v);
    else localStorage.removeItem(k);
  } catch { /* private mode */ }
}

function maskKey(k) {
  if (!k) return "";
  return k.length > 8 ? `${k.slice(0, 4)}…${k.slice(-4)}` : "••••";
}

function ensureModal() {
  let bd = document.getElementById("settings-modal-backdrop");
  if (bd) return bd;
  bd = document.createElement("div");
  bd.className = "modal-backdrop";
  bd.id = "settings-modal-backdrop";
  bd.hidden = true;
  bd.innerHTML = `<div class="modal card card-pad" role="dialog" aria-modal="true" aria-labelledby="settings-title" style="width:min(540px,100%)">
    <div class="modal-head">
      <div>
        <span class="eyebrow" id="settings-eyebrow">API &amp; SEC Configuration</span>
        <h2 id="settings-title">Glaza API &amp; SEC Settings</h2>
      </div>
      <button class="icon-btn" id="settings-close" type="button" aria-label="Close settings">✕</button>
    </div>
    <p class="small muted" id="settings-mode-note"></p>
    <form id="settings-form" class="form" style="margin-top:12px">
      <label>SEC Contact Email <span class="small muted">(required for EDGAR Form 4 &amp; new 10-Ks)</span>
        <input id="set-sec-email" type="email" placeholder="you@example.com" autocomplete="email">
      </label>
      <div class="grid grid-2" id="set-local-runners">
        <label>Primary AI Runner
          <select id="set-runner">
            <option value="gemini_api">Google Gemini API</option>
            <option value="openai_compatible">OpenAI / Compatible</option>
            <option value="antigravity_scheduled">Antigravity Queue ($0)</option>
          </select>
        </label>
        <label>Fallback Runner
          <select id="set-fallback">
            <option value="openai_compatible">OpenAI Fallback</option>
            <option value="gemini_api">Gemini Fallback</option>
            <option value="none">None</option>
          </select>
        </label>
      </div>
      <div class="grid grid-2">
        <label>Google Gemini API Key <span class="small muted" id="set-gem-hint"></span>
          <input id="set-gem-key" type="password" placeholder="Paste AIza… or AQ.… key" autocomplete="off">
        </label>
        <label>OpenAI API Key <span class="small muted" id="set-oai-hint"></span>
          <input id="set-oai-key" type="password" placeholder="Paste sk-… key" autocomplete="off">
        </label>
      </div>
      <div class="grid grid-2" id="set-local-models">
        <label>Gemini Model
          <input id="set-gem-model" type="text" placeholder="gemini-4-hydrogen">
        </label>
        <label>OpenAI Model
          <input id="set-oai-model" type="text" placeholder="gpt-4o-mini">
        </label>
      </div>
      <div class="grid grid-2" style="align-items:center" id="set-local-cap-row">
        <label>Hard API Spend Cap (USD)
          <input id="set-cap" type="number" min="0" step="0.5">
        </label>
        <label class="inline" style="margin-top:18px;cursor:pointer">
          <input id="set-free-gem" type="checkbox" style="width:auto">
          <span>Use Google AI Studio Free Tier ($0)</span>
        </label>
      </div>
      <div id="set-byok-env-box" class="small muted" hidden
        style="padding:10px 12px;border-radius:8px;background:var(--surface-2);border:1px solid var(--border)">
        <strong>Run live AI Q&amp;A &amp; EDGAR loading locally with your own keys:</strong>
        <pre style="margin:6px 0 0;font-family:var(--mono);font-size:12px;overflow-x:auto">cp .env.example .env
# Add SEC_CONTACT_EMAIL, GEMINI_API_KEY, OPENAI_API_KEY
glaza serve --port 8000</pre>
      </div>
      <div class="small muted" id="set-ledger-info"></div>
      <div class="form-error" id="set-error"></div>
      <div class="co-actions" style="justify-content:space-between">
        <button class="btn sm" id="settings-clear-byok" type="button" hidden>Clear browser keys</button>
        <div class="co-actions" style="margin-left:auto">
          <button class="btn" id="settings-cancel" type="button">Cancel</button>
          <button class="btn primary" id="settings-save" type="submit">Save settings</button>
        </div>
      </div>
    </form>
  </div>`;
  document.body.append(bd);
  return bd;
}

export async function openSettingsModal() {
  const bd = ensureModal();
  const status = await fetch("/api/status", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  isLocalMode = Boolean(status);

  document.getElementById("set-local-runners").hidden = !isLocalMode;
  document.getElementById("set-local-models").hidden = !isLocalMode;
  document.getElementById("set-local-cap-row").hidden = !isLocalMode;
  document.getElementById("set-byok-env-box").hidden = isLocalMode;
  document.getElementById("settings-clear-byok").hidden = isLocalMode;
  document.getElementById("set-error").textContent = "";

  if (isLocalMode) {
    document.getElementById("settings-eyebrow").textContent = "Local Configuration";
    document.getElementById("settings-mode-note").innerHTML =
      "Bring your own API keys — saved strictly to git-ignored <code>.env</code> (mode 0600) and preferences to git-ignored <code>config.local.yaml</code>.";
    document.getElementById("set-sec-email").value = status.sec_contact_email || "";
    document.getElementById("set-runner").value = status.runner || "gemini_api";
    document.getElementById("set-fallback").value = status.fallback_runner || "none";
    document.getElementById("set-gem-key").value = "";
    document.getElementById("set-oai-key").value = "";
    document.getElementById("set-gem-hint").textContent = status.gemini_key_configured
      ? `(saved ${status.gemini_key_hint})` : "(not set)";
    document.getElementById("set-oai-hint").textContent = status.openai_key_configured
      ? `(saved ${status.openai_key_hint})` : "(not set)";
    document.getElementById("set-gem-model").value = status.api_model || "gemini-4-hydrogen";
    document.getElementById("set-oai-model").value = status.openai_model || "gpt-4o-mini";
    document.getElementById("set-cap").value = status.max_api_usd ?? 0;
    document.getElementById("set-free-gem").checked = Boolean(status.allow_free_tier_gemini);
    document.getElementById("set-ledger-info").textContent =
      `API spend logged so far: $${Number(status.api_spent_usd || 0).toFixed(4)} · ` +
      `Jobs waiting: ${status.jobs_waiting || 0}`;
  } else {
    const gk = lsGet(LS_GEM_KEY);
    const ok = lsGet(LS_OAI_KEY);
    document.getElementById("settings-eyebrow").textContent = "Browser BYOK Mode (Static Preview)";
    document.getElementById("settings-mode-note").textContent =
      "No personal API keys are bundled with this public site. Enter your own keys here to store them strictly in your browser (localStorage), or run Glaza locally via .env.";
    document.getElementById("set-sec-email").value = lsGet(LS_EMAIL);
    document.getElementById("set-gem-key").value = "";
    document.getElementById("set-oai-key").value = "";
    document.getElementById("set-gem-hint").textContent = gk ? `(saved in browser ${maskKey(gk)})` : "(not set)";
    document.getElementById("set-oai-hint").textContent = ok ? `(saved in browser ${maskKey(ok)})` : "(not set)";
    document.getElementById("set-ledger-info").textContent = "Stored locally in browser localStorage only.";
  }

  bd.hidden = false;

  if (!bound) {
    bound = true;
    const close = () => { bd.hidden = true; };
    document.getElementById("settings-close").addEventListener("click", close);
    document.getElementById("settings-cancel").addEventListener("click", close);
    bd.addEventListener("click", (e) => { if (e.target === bd) close(); });

    document.getElementById("settings-clear-byok").addEventListener("click", () => {
      lsSet(LS_EMAIL, "");
      lsSet(LS_GEM_KEY, "");
      lsSet(LS_OAI_KEY, "");
      document.getElementById("set-sec-email").value = "";
      document.getElementById("set-gem-key").value = "";
      document.getElementById("set-oai-key").value = "";
      document.getElementById("set-gem-hint").textContent = "(cleared)";
      document.getElementById("set-oai-hint").textContent = "(cleared)";
      document.getElementById("set-ledger-info").textContent = "Browser keys cleared from localStorage.";
    });

    document.getElementById("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const errEl = document.getElementById("set-error");
      const saveBtn = document.getElementById("settings-save");
      errEl.textContent = "";
      const email = document.getElementById("set-sec-email").value.trim();
      const gk = document.getElementById("set-gem-key").value.trim();
      const ok = document.getElementById("set-oai-key").value.trim();

      if (!isLocalMode) {
        if (email) lsSet(LS_EMAIL, email);
        if (gk) lsSet(LS_GEM_KEY, gk);
        if (ok) lsSet(LS_OAI_KEY, ok);
        close();
        document.dispatchEvent(new CustomEvent("glaza:settings-updated", { detail: { mode: "browser_byok" } }));
        return;
      }

      saveBtn.disabled = true;
      try {
        const payload = {
          runner: document.getElementById("set-runner").value,
          fallback_runner: document.getElementById("set-fallback").value,
          api_model: document.getElementById("set-gem-model").value.trim(),
          openai_model: document.getElementById("set-oai-model").value.trim(),
          max_api_usd: Number(document.getElementById("set-cap").value || 0),
          allow_free_tier_gemini: document.getElementById("set-free-gem").checked,
        };
        if (email) payload.contact_email = email;
        if (gk) payload.gemini_api_key = gk;
        if (ok) payload.openai_api_key = ok;

        const res = await fetch("/api/settings/local", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
        close();
        document.dispatchEvent(new CustomEvent("glaza:settings-updated", { detail: data }));
      } catch (err) {
        errEl.innerHTML = esc(err.message);
      } finally {
        saveBtn.disabled = false;
      }
    });
  }
}
