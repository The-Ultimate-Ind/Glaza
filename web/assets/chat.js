// Shared Verified "Ask the 10-K" Q&A UI (powers /chat.html and Company/Compare Q&A drawer).

import { esc } from "./app.js";
import { openCitationDrawer, sectionName } from "./analysis.js";
import { openSettingsModal } from "./settings.js";

function renderCiteChips(citations) {
  if (!citations?.length) return "";
  return `<div class="cite-list">
    <div class="small muted" style="font-weight:600">Verified 10-K Citations (click to inspect in context)</div>
    ${citations.map((c, idx) => `<button type="button" class="cite-chip" data-cite-idx="${idx}">
      <div>“${esc(c.quote)}”</div>
      <div class="cite-chip-meta">
        <span><b>${esc(c.ticker)}</b> · FY${c.fiscal_year} · ${esc(sectionName(c.section_id))}</span>
        <span style="color:var(--accent-text);font-weight:600">Inspect in 10-K →</span>
      </div>
    </button>`).join("")}
  </div>`;
}

function renderKeyNumbers(items) {
  if (!items?.length) return "";
  return `<div class="key-num-strip">
    ${items.map((k) => `<span class="key-num-pill"><span class="muted">${esc(k.ticker)} ${esc(k.label)}:</span> <b>${esc(k.value)}</b></span>`).join("")}
  </div>`;
}

function bindCiteClicks(msgEl, citations) {
  msgEl.querySelectorAll("[data-cite-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const c = citations?.[Number(btn.dataset.citeIdx)];
      if (c) openCitationDrawer(c);
    });
  });
}

export function createChatController(mountEl, opts = {}) {
  const {
    mode = "research",
    getTickers = () => opts.tickers || [],
    suggestions = [
      "What are the biggest supply chain and geopolitical risks disclosed?",
      "Compare profitability, cash generation, and AI scores.",
      "How does management discuss capital allocation and AI investments?",
    ],
    sampleItems = [],
  } = opts;

  const history = [];

  mountEl.innerHTML = `<div class="chat-panel">
    <div class="chat-messages" id="chat-thread" aria-live="polite">
      <div class="notice small" id="chat-welcome">
        <div><b>Verified 10-K Research Assistant:</b> Answers pair deterministic XBRL numbers with 10-K quotes checked character-for-character against <code>sections.json</code>.</div>
      </div>
    </div>
    ${suggestions.length ? `<div class="followup-row" id="chat-suggestions">
      ${suggestions.map((s) => `<button type="button" class="followup-btn" data-suggest="${esc(s)}">${esc(s)}</button>`).join("")}
    </div>` : ""}
    <form class="chat-composer" id="chat-form">
      <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center">
        <div class="small muted" id="chat-scope-note"></div>
        <label class="inline small muted" style="gap:6px">Model
          <select id="chat-provider" style="border:1px solid var(--border-strong);border-radius:7px;background:var(--surface);color:var(--text);padding:3px 7px;font-size:12px">
            <option value="auto">Auto (Gemini primary · OpenAI fallback)</option>
            <option value="gemini_api">Google Gemini (Free Tier / API)</option>
            <option value="openai_compatible">OpenAI</option>
          </select>
        </label>
      </div>
      <div class="chat-composer-row">
        <textarea id="chat-input" rows="2" placeholder="Ask about risk factors, strategy, margins, valuation, or filings…"></textarea>
        <button class="btn primary" id="chat-send" type="submit">Ask</button>
      </div>
      <div class="form-error" id="chat-error"></div>
    </form>
  </div>`;

  const thread = mountEl.querySelector("#chat-thread");
  const form = mountEl.querySelector("#chat-form");
  const input = mountEl.querySelector("#chat-input");
  const sendBtn = mountEl.querySelector("#chat-send");
  const errEl = mountEl.querySelector("#chat-error");
  const provEl = mountEl.querySelector("#chat-provider");
  const scopeNote = mountEl.querySelector("#chat-scope-note");

  const updateScope = () => {
    const t = getTickers();
    scopeNote.textContent = t?.length ? `Scoped to: ${t.join(", ")}` : "Scope: Top matching companies in Watchlist";
  };
  updateScope();

  function appendSample(sample) {
    const uMsg = document.createElement("div");
    uMsg.className = "chat-msg user";
    uMsg.innerHTML = `<div class="chat-msg-head"><b>Question</b><span>${esc((sample.tickers || []).join(", "))}</span></div>
      <div>${esc(sample.question)}</div>`;
    const aMsg = document.createElement("div");
    aMsg.className = "chat-msg";
    aMsg.innerHTML = `<div class="chat-msg-head">
        <b>Glaza Verified Brief · ${esc(sample.title)}</b>
        <span class="badge emerald">Pre-verified static sample</span>
      </div>
      ${renderKeyNumbers(sample.key_numbers)}
      <div class="chat-answer">${esc(sample.answer)}</div>
      ${renderCiteChips(sample.citations)}`;
    bindCiteClicks(aMsg, sample.citations);
    thread.append(uMsg, aMsg);
  }

  async function ask(question) {
    const q = question.trim();
    if (!q) return;
    errEl.textContent = "";
    updateScope();
    const tList = getTickers();

    const uMsg = document.createElement("div");
    uMsg.className = "chat-msg user";
    uMsg.innerHTML = `<div class="chat-msg-head"><b>You</b><span>${esc(tList.length ? tList.join(", ") : "Auto-matched")}</span></div>
      <div>${esc(q)}</div>`;
    const pendingMsg = document.createElement("div");
    pendingMsg.className = "chat-msg";
    pendingMsg.innerHTML = `<div class="small muted">Searching 10-K filings, verifying quotes, and synthesizing answer…</div>`;
    thread.append(uMsg, pendingMsg);
    thread.scrollTop = thread.scrollHeight;

    sendBtn.disabled = true;
    input.value = "";
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: q,
          tickers: tList,
          mode,
          provider: provEl.value,
          history: history.slice(-4),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);

      history.push({ role: "user", text: q }, { role: "assistant", text: data.answer });
      const m = data.meta || {};
      const badge = `${esc(m.model || "AI")}${m.free_tier ? " · Free Tier" : m.usd ? ` · $${Number(m.usd).toFixed(4)}` : ""}`;
      pendingMsg.innerHTML = `<div class="chat-msg-head">
          <b>Glaza Analyst</b>
          <span class="badge emerald">${badge}</span>
        </div>
        ${renderKeyNumbers(data.key_numbers)}
        <div class="chat-answer">${esc(data.answer)}</div>
        ${renderCiteChips(data.citations)}
        ${m.unverified_dropped ? `<div class="small muted">${m.unverified_dropped} unverified candidate quote(s) filtered out automatically.</div>` : ""}
        ${(data.follow_ups || []).length ? `<div class="followup-row">${data.follow_ups.map((f) => `<button type="button" class="followup-btn" data-follow="${esc(f)}">${esc(f)}</button>`).join("")}</div>` : ""}`;
      bindCiteClicks(pendingMsg, data.citations);
      pendingMsg.querySelectorAll("[data-follow]").forEach((b) => b.addEventListener("click", () => ask(b.dataset.follow)));
    } catch (err) {
      pendingMsg.remove();
      const raw = String(err.message || "");
      if (raw.includes("GEMINI_API_KEY") || raw.includes("OPENAI_API_KEY") || raw.includes("No API key") || raw.includes("BudgetError")) {
        errEl.innerHTML = `${esc(raw)} <button type="button" class="btn sm" id="chat-open-settings" style="margin-left:6px">Open API Settings</button>`;
        errEl.querySelector("#chat-open-settings")?.addEventListener("click", () => openSettingsModal());
      } else {
        errEl.textContent = raw;
      }
    } finally {
      sendBtn.disabled = false;
      thread.scrollTop = thread.scrollHeight;
    }
  }

  form.addEventListener("submit", (e) => { e.preventDefault(); ask(input.value); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); }
  });
  mountEl.querySelectorAll("[data-suggest]").forEach((b) =>
    b.addEventListener("click", () => ask(b.dataset.suggest)));

  if (sampleItems?.length) {
    sampleItems.slice(0, 2).forEach(appendSample);
  }

  return { ask, updateScope, appendSample };
}

let chatDrawerBound = false;
export function openChatDrawer({ title = "Ask the 10-K", tickers = [], mode = "company", suggestions = [] } = {}) {
  let bd = document.getElementById("chat-drawer-backdrop");
  if (!bd) {
    bd = document.createElement("div");
    bd.className = "drawer-backdrop";
    bd.id = "chat-drawer-backdrop";
    bd.hidden = true;
    bd.innerHTML = `<aside class="drawer" role="dialog" aria-modal="true" aria-labelledby="chat-drawer-title">
      <div class="drawer-head">
        <div>
          <span class="eyebrow">Glaza Analyst Q&amp;A</span>
          <h2 id="chat-drawer-title">${esc(title)}</h2>
        </div>
        <button class="icon-btn" id="chat-drawer-close" type="button" aria-label="Close Q&A drawer">✕</button>
      </div>
      <div class="drawer-body" id="chat-drawer-body"></div>
    </aside>`;
    document.body.append(bd);
  }
  document.getElementById("chat-drawer-title").textContent = title;
  bd.hidden = false;
  createChatController(document.getElementById("chat-drawer-body"), {
    mode,
    tickers,
    suggestions,
  });
  if (!chatDrawerBound) {
    chatDrawerBound = true;
    const close = () => { bd.hidden = true; };
    document.getElementById("chat-drawer-close")?.addEventListener("click", close);
    bd.addEventListener("click", (e) => { if (e.target === bd) close(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !bd.hidden) close(); });
  }
}

async function initChatPage() {
  const app = document.getElementById("chat-page-mount");
  if (!app) return;
  const [{ loadIndex, getOptJSON, renderShell, displayName }] = await Promise.all([import("./app.js")]);
  renderShell("chat");

  const [index, sampleData, apiStatus] = await Promise.all([
    loadIndex(),
    getOptJSON("sample_qa.json"),
    fetch("/api/status", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
  ]);

  const selected = new Set();
  const pickerEl = document.getElementById("chat-ticker-picker");
  const modeNote = document.getElementById("chat-live-banner");

  if (!apiStatus) {
    modeNote.hidden = false;
    modeNote.className = "notice warn";
    modeNote.innerHTML = `<span><b>Static preview mode:</b> Pre-verified Q&amp;A citations below are interactive offline on GitHub Pages. Run <code>.venv/bin/glaza serve</code> and add your free Google AI Studio key in Settings for live custom questions.</span>`;
  } else if (!apiStatus.gemini_key_configured && !apiStatus.openai_key_configured) {
    modeNote.hidden = false;
    modeNote.className = "notice";
    modeNote.innerHTML = `<span><b>Connect an API key to ask live questions:</b> Free Google AI Studio Gemini or OpenAI keys save locally to <code>.env</code>.</span>
      <button type="button" class="btn primary sm" id="banner-open-settings">Configure API key</button>`;
    modeNote.querySelector("#banner-open-settings")?.addEventListener("click", () => openSettingsModal());
  }

  let ctrl;
  const renderPicker = () => {
    pickerEl.innerHTML = index.companies.map((c) => {
      const on = selected.has(c.ticker);
      return `<button type="button" class="chip" data-chat-t="${esc(c.ticker)}" aria-pressed="${on}" title="${esc(displayName(c.name))}">${esc(c.ticker)}</button>`;
    }).join("");
    pickerEl.querySelectorAll("[data-chat-t]").forEach((b) => b.addEventListener("click", () => {
      const t = b.dataset.chatT;
      if (selected.has(t)) selected.delete(t);
      else if (selected.size < 5) selected.add(t);
      renderPicker();
      ctrl?.updateScope();
    }));
  };
  renderPicker();

  const samples = sampleData?.samples || [];
  ctrl = createChatController(app, {
    mode: "research",
    getTickers: () => [...selected],
    sampleItems: samples,
    suggestions: [
      "Which companies have the strongest cybersecurity and regulatory governance?",
      "Compare NVDA, AMD, and AVGO foundry and supply-chain risks.",
      "Compare MSFT, GOOGL, and AMZN margins and AI risk disclosures.",
    ],
  });
}

initChatPage();
