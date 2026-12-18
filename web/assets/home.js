// TradingView-style Market Pulse landing page: universal SEC search + watchlist highlights.

import {
  displayName, esc, fmtDate, fmtMoney, fmtPct, loadIndex, loadSecDirectory,
  renderShell, searchSecItems,
} from "./app.js";
import { aiDeltaPill, loadMeasures, loadSummary } from "./analysis.js";

renderShell("home");

function initHeroSearch(watchSet) {
  const input = document.getElementById("hero-ticker-search");
  const drop = document.getElementById("hero-search-dd");
  if (!input || !drop) return;

  let activeIdx = -1;
  let curHits = [];

  const renderDrop = async () => {
    const q = input.value.trim();
    if (!q) {
      drop.hidden = true;
      input.setAttribute("aria-expanded", "false");
      curHits = [];
      return;
    }
    const items = await loadSecDirectory();
    curHits = searchSecItems(items, q, watchSet, 10);
    activeIdx = 0;
    if (!curHits.length) {
      drop.innerHTML = `<div class="small muted" style="padding:10px 12px">No SEC ticker matches “${esc(q)}”.</div>`;
    } else {
      drop.innerHTML = curHits.map((h, i) => `<button type="button" class="search-dd-item" role="option"
        data-t="${esc(h.ticker)}" aria-selected="${i === 0}">
        <span class="search-dd-left"><span class="ticker">${esc(h.ticker)}</span>
          <span class="search-dd-name">${esc(displayName(h.name))}</span></span>
        <span class="badge ${h.inWatch ? "emerald" : ""}">${h.inWatch ? "Watchlist" : "Analyze →"}</span>
      </button>`).join("");
      drop.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("mousedown", (e) => {
        e.preventDefault();
        location.href = `company.html?t=${encodeURIComponent(b.dataset.t)}`;
      }));
    }
    drop.hidden = false;
    input.setAttribute("aria-expanded", "true");
  };

  input.addEventListener("input", renderDrop);
  input.addEventListener("focus", () => { if (input.value.trim()) renderDrop(); });
  input.addEventListener("blur", () => setTimeout(() => { drop.hidden = true; }, 140));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { drop.hidden = true; input.blur(); return; }
    if (!curHits.length) {
      if (e.key === "Enter" && input.value.trim()) {
        location.href = `company.html?t=${encodeURIComponent(input.value.trim().toUpperCase())}`;
      }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      activeIdx = (activeIdx + (e.key === "ArrowDown" ? 1 : -1) + curHits.length) % curHits.length;
      drop.querySelectorAll("[data-t]").forEach((b, i) =>
        b.setAttribute("aria-selected", String(i === activeIdx)));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const pick = curHits[activeIdx] || curHits[0];
      if (pick) location.href = `company.html?t=${encodeURIComponent(pick.ticker)}`;
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    e.preventDefault();
    input.focus();
  });
}

function compositeFor(ticker, summary, measures) {
  const got = summary[ticker]?.measures || {};
  const enabled = measures.filter((m) => m.enabled);
  const scored = enabled.filter((m) => got[m.id]?.[0] === "scored");
  if (!scored.length) return null;
  return scored.reduce((s, m) => s + got[m.id][1], 0) / scored.length;
}

function renderPulseLists(index, summary, measures) {
  const companies = index?.companies || [];
  const pillsEl = document.getElementById("hero-quick-pills");
  const topPicks = companies.slice().sort((a, b) => (b.revenue || 0) - (a.revenue || 0)).slice(0, 8);
  pillsEl.innerHTML = topPicks.map((c) =>
    `<a class="pulse-pill" href="company.html?t=${encodeURIComponent(c.ticker)}">
      <b>${esc(c.ticker)}</b><span>${esc(displayName(c.name))}</span>
    </a>`
  ).join("");

  const aiEl = document.getElementById("pulse-top-ai");
  const withAi = companies
    .map((c) => ({ c, avg: compositeFor(c.ticker, summary, measures), prior: summary[c.ticker]?.prior_composite }))
    .filter((x) => x.avg != null)
    .sort((a, b) => b.avg - a.avg)
    .slice(0, 5);

  aiEl.innerHTML = withAi.length
    ? withAi.map(({ c, avg, prior }) => {
        const delta = prior != null ? aiDeltaPill(avg, prior) : "";
        return `<a class="pulse-row" href="company.html?t=${encodeURIComponent(c.ticker)}">
          <div class="pulse-left">
            <span class="ticker">${esc(c.ticker)}</span>
            <div>
              <div class="pulse-name">${esc(displayName(c.name))}</div>
              <div class="small muted">${esc(c.sector || "")}</div>
            </div>
          </div>
          <div class="pulse-right">
            ${delta}
            <span class="badge emerald">${avg.toFixed(1)}/10</span>
          </div>
        </a>`;
      }).join("")
    : `<div class="small muted" style="padding:12px 0">No AI-scored filings yet. Search any ticker above to analyze.</div>`;

  const recEl = document.getElementById("pulse-recent");
  const recent = companies
    .slice()
    .sort((a, b) => String(b.period_end || "").localeCompare(String(a.period_end || "")))
    .slice(0, 5);

  recEl.innerHTML = recent.length
    ? recent.map((c) => {
        const yoy = c.revenue_yoy != null ? fmtPct(c.revenue_yoy, { signed: true }) : "—";
        const yoyCls = c.revenue_yoy == null ? "muted" : c.revenue_yoy >= 0 ? "bt-pos" : "bt-neg";
        return `<a class="pulse-row" href="company.html?t=${encodeURIComponent(c.ticker)}">
          <div class="pulse-left">
            <span class="ticker">${esc(c.ticker)}</span>
            <div>
              <div class="pulse-name">${esc(displayName(c.name))}</div>
              <div class="small muted">FY${c.latest_fiscal_year} · ${esc(fmtDate(c.period_end))}</div>
            </div>
          </div>
          <div class="pulse-right">
            <span class="num">${c.revenue != null ? esc(fmtMoney(c.revenue)) : "—"}</span>
            <span class="small num ${yoyCls}">${esc(yoy)}</span>
          </div>
        </a>`;
      }).join("")
    : `<div class="small muted" style="padding:12px 0">No watchlist companies yet. Search any US ticker above to begin.</div>`;
}

async function main() {
  let watchSet = new Set();
  initHeroSearch(watchSet);
  loadSecDirectory(); // warm 10,348-ticker directory cache in background
  try {
    const [index, summary, measures] = await Promise.all([loadIndex(), loadSummary(), loadMeasures()]);
    (index?.companies || []).forEach((c) => watchSet.add(c.ticker));
    renderPulseLists(index, summary, measures);
  } catch {
    document.getElementById("pulse-top-ai").innerHTML =
      `<div class="small muted" style="padding:12px 0">Search any US ticker above or open <a href="dashboard.html">Dashboard</a>.</div>`;
    document.getElementById("pulse-recent").innerHTML =
      `<div class="small muted" style="padding:12px 0">Ready for live SEC EDGAR search.</div>`;
  }
}

main();
