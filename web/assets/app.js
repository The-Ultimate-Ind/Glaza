// Shared helpers for every Glaza page: data loading, formatting, page shell, tooltips.

import { openSettingsModal } from "./settings.js";

const DATA_DIR = "data/";

export async function getJSON(path) {
  const res = await fetch(DATA_DIR + path, { cache: "no-cache" });
  if (!res.ok) throw new Error(`Could not load ${path} (HTTP ${res.status})`);
  return res.json();
}
export async function getOptJSON(path) {
  try {
    const res = await fetch(DATA_DIR + path, { cache: "no-cache" });
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}
export const loadIndex = () => getJSON("index.json");
export const loadCard = (ticker) => getJSON(`companies/${encodeURIComponent(ticker)}.json`);
export const loadScreener = () => getOptJSON("screener.json");
export const loadBacktest = () => getOptJSON("backtest.json");
export const loadMarket = () => getOptJSON("market.json");
export const loadQuarterly = (ticker) => getOptJSON(`quarterly/${encodeURIComponent(ticker)}.json`);
export const loadInsiders = (ticker) => getOptJSON(`insiders/${encodeURIComponent(ticker)}.json`);
export const loadDiff = (ticker) => getOptJSON(`diffs/${encodeURIComponent(ticker)}.json`);

let dirPromise = null;
export function loadSecDirectory() {
  if (!dirPromise) {
    dirPromise = getOptJSON("sec_directory.json").then((d) => d?.items || []);
  }
  return dirPromise;
}

export function searchSecItems(items, query, watchlistSet = new Set(), limit = 10) {
  const q = (query || "").trim();
  if (!q || !items?.length) return [];
  const qUp = q.toUpperCase();
  const qLow = q.toLowerCase();
  const hits = [];
  for (let i = 0; i < items.length; i++) {
    const [ticker, name, cik] = items[i];
    const nLow = name.toLowerCase();
    let rank = 9;
    if (ticker === qUp) rank = 0;
    else if (ticker.startsWith(qUp)) rank = 1;
    else if (nLow.startsWith(qLow)) rank = 2;
    else if (nLow.includes(` ${qLow}`)) rank = 3;
    else if (ticker.includes(qUp) || nLow.includes(qLow)) rank = 4;
    else continue;
    const inWatch = watchlistSet.has(ticker);
    hits.push({ rank, inWatch, i, ticker, name, cik });
  }
  hits.sort((a, b) => a.rank - b.rank || (b.inWatch - a.inWatch) || a.i - b.i);
  return hits.slice(0, limit);
}

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

const MULTIPLE_RATIOS = new Set(["current_ratio", "debt_to_equity"]);
const MINUS = "−";

export function fmtMoney(v, digits = 1) {
  if (v == null) return "—";
  const a = Math.abs(v);
  const sign = v < 0 ? MINUS : "";
  if (a >= 1e12) return `${sign}$${(a / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `${sign}$${(a / 1e9).toFixed(digits)}B`;
  if (a >= 1e6) return `${sign}$${(a / 1e6).toFixed(digits)}M`;
  return `${sign}$${a.toLocaleString("en-US")}`;
}
export function fmtCount(v) {
  if (v == null) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  return v.toLocaleString("en-US");
}
export function fmtPct(v, { digits = 1, signed = false } = {}) {
  if (v == null) return "—";
  const s = (Math.abs(v) * 100).toFixed(digits) + "%";
  if (v < 0) return MINUS + s;
  return signed && v > 0 ? "+" + s : s;
}
export function fmtMultiple(v) {
  return v == null ? "—" : `${v.toFixed(2)}×`;
}

export function fmtValue(value, unit, id) {
  if (value == null) return "—";
  if (unit === "USD") return fmtMoney(value);
  if (unit === "USD/shares") return (value < 0 ? MINUS : "") + "$" + Math.abs(value).toFixed(2);
  if (unit === "shares") return fmtCount(value);
  if (MULTIPLE_RATIOS.has(id)) return fmtMultiple(value);
  return fmtPct(value, { signed: id && id.endsWith("_yoy") });
}

export function cellText(metric, id) {
  if (!metric) return "—";
  if (metric.status === "not_meaningful") return "n/m";
  if (metric.value == null) return "—";
  return fmtValue(metric.value, metric.unit, id);
}

const NAME_EXCEPTIONS = { NVIDIA: "NVIDIA", JPMORGAN: "JPMorgan", AMD: "AMD", IBM: "IBM" };

export function displayName(name) {
  if (!name) return name;
  const words = name.split(/\s+/).filter((w) => !w.startsWith("/"));
  const caps = words.filter((w) => /[A-Z]{3,}/.test(w) && w === w.toUpperCase());
  if (caps.length === 0 || caps.length < words.length / 2) return words.join(" ");
  return words.map((w) => {
    if (NAME_EXCEPTIONS[w]) return NAME_EXCEPTIONS[w];
    if (w !== w.toUpperCase() || w === "&") return w;
    return w.charAt(0) + w.slice(1).toLowerCase();
  }).join(" ").replace(/ Com\b/, ".com");
}

export function fmtDate(iso) {
  if (!iso) return "—";
  const [y, m, d] = iso.split("-").map(Number);
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${months[m - 1]} ${d}, ${y}`;
}

export function statementLabel(type) {
  return { bank: "Bank", insurer: "Insurer" }[type] || null;
}

// ----------------------------------------------------------------- page shell

const LOGO = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
  <path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>
  <circle cx="12" cy="12" r="2.8" fill="currentColor"/></svg>`;
const SUN = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
  stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="3"/>
  <path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1"/></svg>`;
const MOON = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
  stroke-width="1.6" stroke-linejoin="round" aria-hidden="true">
  <path d="M13.5 9.5A5.5 5.5 0 0 1 6.5 2.5a5.5 5.5 0 1 0 7 7Z"/></svg>`;

function storedTheme() {
  try { return localStorage.getItem("theme"); } catch { return null; }
}
function currentTheme() {
  const t = document.documentElement.dataset.theme;
  if (t) return t;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("theme", t); } catch { /* private mode */ }
  document.dispatchEvent(new CustomEvent("themechange"));
}

export function renderShell(active) {
  const saved = storedTheme();
  if (saved) document.documentElement.dataset.theme = saved;

  const nav = [
    ["index.html", "Companies", "home"],
    ["screener.html", "Screener", "screener"],
    ["compare.html", "Compare", "compare"],
    ["backtest.html", "Backtest", "backtest"],
    ["chat.html", "Research Chat", "chat"],
    ["measures.html", "Measures", "measures"],
    ["methodology.html", "Methodology", "methodology"],
  ];
  const GEAR = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
    stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <circle cx="8" cy="8" r="2.2"/><path d="M8 1.5v1.4M8 13.1v1.4M1.5 8h1.4M13.1 8h1.4M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1"/></svg>`;
  const header = document.createElement("header");
  header.className = "site-header";
  header.innerHTML = `<div class="container">
      <a class="brand" href="index.html" aria-label="Glaza home"><span class="brand-mark">${LOGO}</span>
        <span class="brand-name">Glaza</span> <small>Eyes on every 10-K</small></a>
      <nav class="nav" aria-label="Main">${nav.map(([href, label, id]) =>
        `<a href="${href}" ${id === active ? 'aria-current="page"' : ""}>${label}</a>`).join("")}
      </nav>
      <div class="header-search">
        <label class="visually-hidden" for="global-ticker-search">Search all US SEC tickers</label>
        <input id="global-ticker-search" type="search" placeholder="Search 10,000+ SEC tickers…" autocomplete="off" aria-expanded="false" aria-controls="global-search-dd">
        <div class="search-dd" id="global-search-dd" role="listbox" hidden></div>
      </div>
      <div class="header-tools">
        <button class="icon-btn" id="settings-toggle" type="button" hidden title="Local API &amp; SEC settings" aria-label="API and SEC settings">${GEAR}</button>
        <button class="icon-btn" id="theme-toggle" type="button"></button>
      </div>
    </div>`;
  document.body.prepend(header);

  const gInput = header.querySelector("#global-ticker-search");
  const gDrop = header.querySelector("#global-search-dd");
  let watchSet = new Set();
  let activeIdx = -1;
  let curHits = [];
  loadIndex().then((idx) => { watchSet = new Set((idx?.companies || []).map((c) => c.ticker)); }).catch(() => {});

  const renderDrop = async () => {
    const q = gInput.value.trim();
    if (!q) { gDrop.hidden = true; gInput.setAttribute("aria-expanded", "false"); curHits = []; return; }
    const items = await loadSecDirectory();
    curHits = searchSecItems(items, q, watchSet, 10);
    activeIdx = 0;
    if (!curHits.length) {
      gDrop.innerHTML = `<div class="small muted" style="padding:10px 12px">No SEC ticker matches “${esc(q)}”.</div>`;
    } else {
      gDrop.innerHTML = curHits.map((h, i) => `<button type="button" class="search-dd-item" role="option"
        data-t="${esc(h.ticker)}" aria-selected="${i === 0}">
        <span class="search-dd-left"><span class="ticker">${esc(h.ticker)}</span>
          <span class="search-dd-name">${esc(displayName(h.name))}</span></span>
        <span class="badge ${h.inWatch ? "emerald" : ""}">${h.inWatch ? "Watchlist" : "Analyze →"}</span>
      </button>`).join("");
      gDrop.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("mousedown", (e) => {
        e.preventDefault();
        location.href = `company.html?t=${encodeURIComponent(b.dataset.t)}`;
      }));
    }
    gDrop.hidden = false;
    gInput.setAttribute("aria-expanded", "true");
  };
  gInput?.addEventListener("input", renderDrop);
  gInput?.addEventListener("focus", () => { if (gInput.value.trim()) renderDrop(); });
  gInput?.addEventListener("blur", () => setTimeout(() => { gDrop.hidden = true; }, 140));
  gInput?.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { gDrop.hidden = true; gInput.blur(); return; }
    if (!curHits.length) {
      if (e.key === "Enter" && gInput.value.trim()) {
        location.href = `company.html?t=${encodeURIComponent(gInput.value.trim().toUpperCase())}`;
      }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      activeIdx = (activeIdx + (e.key === "ArrowDown" ? 1 : -1) + curHits.length) % curHits.length;
      gDrop.querySelectorAll("[data-t]").forEach((b, i) =>
        b.setAttribute("aria-selected", String(i === activeIdx)));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const pick = curHits[activeIdx] || curHits[0];
      if (pick) location.href = `company.html?t=${encodeURIComponent(pick.ticker)}`;
    }
  });

  const settingsBtn = header.querySelector("#settings-toggle");
  settingsBtn?.addEventListener("click", () => openSettingsModal());
  fetch("/api/status", { cache: "no-cache" }).then((r) => {
    if (r.ok && settingsBtn) settingsBtn.hidden = false;
  }).catch(() => {});

  const btn = header.querySelector("#theme-toggle");
  const paint = () => {
    const dark = currentTheme() === "dark";
    btn.innerHTML = dark ? SUN : MOON;
    btn.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
  };
  btn.addEventListener("click", () => {
    applyTheme(currentTheme() === "dark" ? "light" : "dark");
    paint();
  });
  paint();

  const footer = document.createElement("footer");
  footer.className = "site-footer";
  footer.innerHTML = `<div class="container">
      <span>Glaza · Data from SEC EDGAR (XBRL companyfacts &amp; submissions). Numbers by rules; AI scores verified verbatim against 10-K text.</span>
      <span>Open-source research platform · Not investment advice.</span>
    </div>`;
  document.body.append(footer);
}

// ------------------------------------------------------------------- tooltips

let tipEl = null;
function tip() {
  if (!tipEl) {
    tipEl = document.createElement("div");
    tipEl.className = "tooltip";
    tipEl.setAttribute("role", "tooltip");
    document.body.append(tipEl);
  }
  return tipEl;
}

export function showTip(content, x, y) {
  const t = tip();
  t.replaceChildren();
  if (content.title) {
    const h = document.createElement("div");
    h.className = "tt-title";
    h.textContent = content.title;
    t.append(h);
  }
  for (const r of content.rows || []) {
    const row = document.createElement("div");
    row.className = "tt-row";
    const k = document.createElement("span");
    k.className = "tt-key";
    if (r.color) {
      const i = document.createElement("i");
      i.style.background = r.color;
      k.append(i);
    }
    k.append(r.key);
    const v = document.createElement("span");
    v.className = "tt-val";
    v.textContent = r.value;
    row.append(k, v);
    t.append(row);
  }
  if (content.note) {
    const n = document.createElement("div");
    n.className = "tt-note";
    n.textContent = content.note;
    t.append(n);
  }
  t.classList.add("show");
  const pad = 14;
  const { width, height } = t.getBoundingClientRect();
  let left = x + pad, top = y + pad;
  if (left + width > innerWidth - 8) left = x - width - pad;
  if (top + height > innerHeight - 8) top = y - height - pad;
  t.style.left = `${Math.max(8, left)}px`;
  t.style.top = `${Math.max(8, top)}px`;
}
export function hideTip() { tipEl?.classList.remove("show"); }

export function bindTips(root = document) {
  root.querySelectorAll("[data-tip-json]").forEach((node) => {
    const content = JSON.parse(node.dataset.tipJson);
    node.addEventListener("mouseenter", (e) => showTip(content, e.clientX, e.clientY));
    node.addEventListener("mousemove", (e) => showTip(content, e.clientX, e.clientY));
    node.addEventListener("mouseleave", hideTip);
    node.addEventListener("focus", () => {
      const r = node.getBoundingClientRect();
      showTip(content, r.left, r.bottom);
    });
    node.addEventListener("blur", hideTip);
  });
}
export function tipAttr(content) {
  return `data-tip-json="${esc(JSON.stringify(content))}" tabindex="0"`;
}

export function metricTip(label, fy, metric) {
  const status = {
    reported: "Reported in XBRL",
    derived: "Derived from reported lines",
    computed: "Computed",
    missing: "Not reported",
    not_meaningful: "Not meaningful",
  }[metric.status] || metric.status;
  const rows = [{ key: "Status", value: status }];
  if (metric.tag) rows.push({ key: "XBRL tag", value: metric.tag });
  if (metric.source_accession) rows.push({ key: "Filing", value: metric.source_accession });
  return { title: `${label} · FY${fy}`, rows, note: metric.note || undefined };
}

export function showError(container, err, { ticker } = {}) {
  const is404 = /\b404\b/.test(err?.message || "");
  if (ticker && is404) {
    container.innerHTML = `<div class="card card-pad" style="display:grid;gap:10px;max-width:560px">
      <h2>Ticker <code>${esc(ticker.toUpperCase())}</code> is not in Glaza yet</h2>
      <p class="muted">It isn’t part of the current exported universe. You can return to the company directory or add it via the <b>+ Add ticker</b> button on the home page when running locally.</p>
      <div><a class="btn primary sm" href="index.html">← Back to all companies</a></div>
    </div>`;
    return;
  }
  container.innerHTML = `<div class="card error">Could not load the data: ${esc(err.message)}.
    <div style="margin-top:8px"><a class="btn sm" href="index.html">← Back to all companies</a></div></div>`;
}
