// Home page: headline stats, searchable/sortable table, and local-mode Add Ticker + Cache badge.

import {
  bindTips, displayName, esc, fmtDate, fmtMoney, fmtPct, loadIndex, loadSecDirectory,
  renderShell, searchSecItems, showError, statementLabel, tipAttr,
} from "./app.js";
import { aiDeltaPill, loadMeasures, loadSummary } from "./analysis.js";

renderShell("home");

const state = { sort: "revenue", dir: -1, query: "", type: "all" };
let index, summary = {}, measures = [];

function aiStats(c) {
  const got = summary[c.ticker]?.measures || {};
  const on = measures.filter((m) => m.enabled);
  const scored = on.filter((m) => got[m.id]?.[0] === "scored");
  if (!scored.length) return { avg: null, scored, on };
  const avg = scored.reduce((s, m) => s + got[m.id][1], 0) / scored.length;
  return { avg, scored, on };
}

const COLUMNS = [
  { id: "name", label: "Company", get: (c) => displayName(c.name), type: "text" },
  { id: "period_end", label: "Fiscal year", get: (c) => c.period_end, type: "text" },
  { id: "revenue", label: "Revenue", get: (c) => c.revenue, type: "num", fmt: fmtMoney },
  { id: "revenue_yoy", label: "Growth", get: (c) => c.revenue_yoy, type: "num",
    fmt: (v) => fmtPct(v, { signed: true }) },
  { id: "net_margin", label: "Net margin", get: (c) => c.net_margin, type: "num", fmt: fmtPct },
  { id: "roe", label: "ROE", get: (c) => c.roe, type: "num", fmt: fmtPct },
  { id: "free_cash_flow", label: "Free cash flow", get: (c) => c.free_cash_flow, type: "num",
    fmt: fmtMoney },
  { id: "ai_score", label: "AI score", get: (c) => aiStats(c).avg, type: "num" },
];

function statTiles(idx) {
  const n = idx.companies.length;
  const sum = (k) => idx.companies.reduce((a, c) => a + (c.checks[k] || 0), 0);
  const passed = sum("pass"), failed = sum("fail"), untestable = sum("not_testable");
  const flagged = idx.companies.filter((c) => c.statement_type !== "standard").length;
  const tiles = [
    ["Companies", n, `${flagged} flagged as bank or insurer`],
    ["10-K filings", n * idx.fiscal_years_per_company,
      `${idx.fiscal_years_per_company} fiscal years per company`],
    ["Data checks passed", `${passed} of ${passed + failed}`,
      `${untestable} not testable · ${failed} failed`],
    ["SEC data as of", fmtDate(idx.data_as_of), "Cached from SEC EDGAR"],
  ];
  document.getElementById("stats").innerHTML = tiles.map(([label, value, sub]) =>
    `<div class="card stat"><span class="stat-label">${esc(label)}</span>
      <span class="stat-value">${esc(value)}</span><span class="stat-sub">${esc(sub)}</span>
    </div>`).join("");
}

function scorePills(c) {
  const { avg, scored, on } = aiStats(c);
  if (avg == null) return `<span class="badge">Not scored yet</span>`;
  const rec = summary[c.ticker] || {};
  const got = rec.measures || {};
  const label = avg.toFixed(1);
  const rows = scored.map((m) => ({ key: m.name, value: `${got[m.id][1]} / 10` }));
  const deltaBadge = rec.prior_composite != null ? ` ${aiDeltaPill(avg, rec.prior_composite)}` : "";
  return `<span class="badge emerald" ${tipAttr({ title: `AI average ${label}/10 (10 = most favorable)`, rows })}>
    ${label}/10 · ${scored.length}/${on.length}</span>${deltaBadge}`;
}

function cell(c, col) {
  const v = col.get(c);
  if (col.type !== "num") return esc(v);
  if (v == null) return c.not_meaningful.includes(col.id) ? "n/m" : "—";
  return esc(col.fmt(v));
}

function renderTable() {
  const q = state.query.toLowerCase();
  let rows = index.companies.filter((c) =>
    (!q || [c.ticker, c.name, displayName(c.name), c.sector, c.sic_description]
      .some((s) => (s || "").toLowerCase().includes(q))) &&
    (state.type === "all"
      || (state.type === "scored" && aiStats(c).avg != null)
      || (state.type === "standard" && c.statement_type === "standard")
      || (state.type === "flagged" && c.statement_type !== "standard")));

  const col = COLUMNS.find((x) => x.id === state.sort);
  rows = rows.slice().sort((a, b) => {
    const va = col.get(a), vb = col.get(b);
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    return (col.type === "num" ? va - vb : String(va).localeCompare(String(vb))) * state.dir;
  });

  const head = COLUMNS.map((c) => {
    const sorted = c.id === state.sort;
    const aria = sorted ? `aria-sort="${state.dir > 0 ? "ascending" : "descending"}"` : "";
    const arrow = sorted ? (state.dir > 0 ? "▲" : "▼") : "▼";
    return `<th class="${c.type === "num" && c.id !== "ai_score" ? "r" : ""}" ${aria}>
      <button class="sort-btn" data-sort="${c.id}">${esc(c.label)}
        <span class="arrow" aria-hidden="true">${arrow}</span></button></th>`;
  }).join("");

  const body = rows.map((c) => {
    const flag = statementLabel(c.statement_type);
    return `<tr class="link" data-href="company.html?t=${encodeURIComponent(c.ticker)}">
      <td><div class="co-cell"><span class="ticker">${esc(c.ticker)}</span>
        <span><a class="name" href="company.html?t=${encodeURIComponent(c.ticker)}">${esc(displayName(c.name))}</a>
        ${flag ? `<span class="badge flag">${flag}</span>` : ""}
        <br><span class="small muted">${esc(c.sector || "")}</span></span></div></td>
      <td>FY${c.latest_fiscal_year}<br><span class="small muted">${esc(fmtDate(c.period_end))}</span></td>
      ${COLUMNS.slice(2, -1).map((cdef) => `<td class="r">${cell(c, cdef)}</td>`).join("")}
      <td>${scorePills(c)}</td></tr>`;
  }).join("");

  const wrap = document.getElementById("table");
  wrap.innerHTML = rows.length
    ? `<table class="data"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`
    : `<div class="skeleton">No Watchlist company matches “${esc(state.query)}”.</div>`;

  if (q) {
    loadSecDirectory().then((items) => {
      const watchSet = new Set(index.companies.map((c) => c.ticker));
      const extra = searchSecItems(items, q, watchSet, 8).filter((h) => !h.inWatch);
      let extraBox = document.getElementById("sec-edgar-matches");
      if (!extraBox) {
        extraBox = document.createElement("div");
        extraBox.id = "sec-edgar-matches";
        extraBox.style.marginTop = "12px";
        wrap.parentElement.after(extraBox);
      }
      extraBox.innerHTML = extra.length
        ? `<div class="card card-pad" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <span class="small muted"><b>Also on SEC EDGAR</b> (click to load on demand):</span>
            ${extra.map((h) => `<a class="btn sm" href="company.html?t=${encodeURIComponent(h.ticker)}">
              <span class="ticker">${esc(h.ticker)}</span> ${esc(displayName(h.name))} →</a>`).join("")}
          </div>`
        : "";
    });
  } else {
    const oldBox = document.getElementById("sec-edgar-matches");
    if (oldBox) oldBox.innerHTML = "";
  }

  wrap.querySelectorAll("[data-sort]").forEach((b) => b.addEventListener("click", () => {
    const id = b.dataset.sort;
    if (state.sort === id) state.dir *= -1;
    else { state.sort = id; state.dir = COLUMNS.find((c) => c.id === id).type === "num" ? -1 : 1; }
    renderTable();
  }));
  wrap.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", (e) => {
    if (!e.target.closest("a, button, [data-tip-json]")) location.href = tr.dataset.href;
  }));
  bindTips(wrap);
}

async function setupLocalFeatures() {
  let status;
  try {
    const res = await fetch("/api/status", { cache: "no-cache" });
    if (!res.ok) return;
    status = await res.json();
  } catch {
    return; // Static host (e.g. GitHub Pages): stay silent
  }

  const actions = document.getElementById("local-actions");
  const badge = document.getElementById("cache-badge");
  const updateBtn = document.getElementById("open-check-updates");
  const updateBanner = document.getElementById("home-update-banner");
  const modal = document.getElementById("ticker-modal");
  const openBtn = document.getElementById("open-add-ticker");
  const closeBtn = document.getElementById("close-add-ticker");
  const cancelBtn = document.getElementById("cancel-add-ticker");
  const form = document.getElementById("add-ticker-form");
  const input = document.getElementById("ticker-input");
  const emailWrap = document.getElementById("sec-email-wrap");
  const emailInput = document.getElementById("sec-email-input");
  const emailSaved = document.getElementById("sec-email-saved");
  const emailDisplay = document.getElementById("sec-email-display");
  const editEmailBtn = document.getElementById("edit-sec-email");
  const statusEl = document.getElementById("add-ticker-status");
  const submitBtn = document.getElementById("submit-add-ticker");

  const syncEmailUi = () => {
    const hasEmail = Boolean(status.sec_email_configured);
    emailWrap.hidden = hasEmail;
    emailInput.required = !hasEmail;
    emailSaved.hidden = !hasEmail;
    if (hasEmail) emailDisplay.textContent = status.sec_contact_email || "configured";
  };

  if (status.cache) {
    badge.textContent = `${status.cache.filings_cached} filings cached (${status.cache.disk_mb} MB)`;
  }
  syncEmailUi();
  actions.hidden = false;

  editEmailBtn.addEventListener("click", () => {
    emailSaved.hidden = true;
    emailWrap.hidden = false;
    emailInput.value = status.sec_contact_email || "";
    emailInput.required = true;
    emailInput.focus();
  });

  const runUpdateCheck = async (contactEmail = null) => {
    updateBtn.disabled = true;
    updateBanner.hidden = false;
    updateBanner.innerHTML = "<span>Checking SEC EDGAR for new 10-Ks and 10-K/A amendments…</span>";
    try {
      const payload = contactEmail ? { contact_email: contactEmail } : {};
      const res = await fetch("/api/updates", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const task = await res.json();
      if (!res.ok) throw new Error(task.error || `HTTP ${res.status}`);
      if (contactEmail) {
        status.sec_email_configured = true;
        status.sec_contact_email = contactEmail;
        syncEmailUi();
      }
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const tRes = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}`);
        const t = await tRes.json();
        if (t.status === "done") {
          const r = t.result;
          updateBanner.innerHTML = `<span><strong>EDGAR check complete:</strong> ${r.skipped.length} up to date, ${r.found.length} new, ${r.downloaded.length} downloaded, ${r.failed.length} failed.</span>`;
          [index, summary, measures] = await Promise.all([loadIndex(), loadSummary(), loadMeasures()]);
          statTiles(index);
          renderTable();
          updateBtn.disabled = false;
          return;
        }
        if (t.status === "error") throw new Error(t.error);
        updateBanner.innerHTML = `<span>Checking SEC EDGAR… (${(i + 1) * 2}s)</span>`;
      }
      throw new Error("Update check timed out.");
    } catch (err) {
      updateBanner.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
      updateBtn.disabled = false;
    }
  };

  updateBtn.addEventListener("click", () => {
    if (!status.sec_email_configured) {
      updateBanner.hidden = false;
      updateBanner.innerHTML = `<form id="inline-sec-form" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;width:100%">
        <span><strong>SEC Contact Email required once:</strong></span>
        <input type="email" required placeholder="you@example.com" id="inline-sec-email"
          style="padding:5px 9px;border:1px solid var(--border-strong);border-radius:7px;background:var(--surface);min-width:210px">
        <button class="btn primary sm" type="submit">Save &amp; check updates</button>
      </form>`;
      document.getElementById("inline-sec-form").addEventListener("submit", (ev) => {
        ev.preventDefault();
        runUpdateCheck(document.getElementById("inline-sec-email").value.trim());
      });
      return;
    }
    runUpdateCheck();
  });

  const closeModal = () => { modal.hidden = true; };
  openBtn.addEventListener("click", () => {
    statusEl.textContent = !status.api_version
      ? "Note: restart glaza serve in Terminal (Ctrl+C, then .venv/bin/glaza serve) to enable the latest features."
      : "";
    input.value = "";
    syncEmailUi();
    modal.hidden = false;
    input.focus();
  });
  closeBtn.addEventListener("click", closeModal);
  cancelBtn.addEventListener("click", closeModal);
  modal.addEventListener("click", (e) => { if (e.target === modal) closeModal(); });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const ticker = input.value.trim().toUpperCase();
    const contactEmail = !emailWrap.hidden ? emailInput.value.trim() : null;
    if (!ticker) return;
    submitBtn.disabled = true;
    statusEl.textContent = `Queuing ${ticker}…`;
    try {
      const payload = contactEmail ? { ticker, contact_email: contactEmail } : { ticker };
      const res = await fetch("/api/tickers/add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const task = await res.json();
      if (!res.ok) throw new Error(task.error || `HTTP ${res.status}`);
      if (contactEmail) {
        status.sec_email_configured = true;
        status.sec_contact_email = contactEmail;
        syncEmailUi();
      }

      for (let i = 0; i < 90; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const tRes = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}`);
        const t = await tRes.json();
        if (t.status === "done") {
          const r = t.result;
          const aiNote = r.auto_scored
            ? `FY${r.latest_fiscal_year} scored automatically!`
            : `FY${r.latest_fiscal_year ?? ""} queued for Antigravity ($0 API).`.trim();
          statusEl.textContent = `Added ${ticker}: ${r.filings_downloaded} downloaded, ${r.filings_reused_from_cache} reused from cache. ${aiNote}`;
          [index, summary, measures] = await Promise.all([loadIndex(), loadSummary(), loadMeasures()]);
          statTiles(index);
          renderTable();
          submitBtn.disabled = false;
          setTimeout(closeModal, 1200);
          return;
        }
        if (t.status === "error") throw new Error(t.error);
        const stepMsg = t.progress || `Fetching & caching ${ticker}…`;
        statusEl.textContent = `${stepMsg} (${(i + 1) * 2}s)`;
      }
      throw new Error("Timed out waiting for background task.");
    } catch (err) {
      const msg = (!status.api_version || String(err.message).includes("unknown action"))
        ? "Your local glaza serve process is outdated — restart it in Terminal (Ctrl+C, then .venv/bin/glaza serve)."
        : err.message;
      statusEl.innerHTML = `<span class="form-error">${esc(msg)}</span>`;
      submitBtn.disabled = false;
    }
  });
}

async function main() {
  try {
    [index, summary, measures] = await Promise.all([loadIndex(), loadSummary(), loadMeasures()]);
  } catch (err) {
    showError(document.getElementById("table"), err);
    return;
  }
  statTiles(index);
  renderTable();
  document.getElementById("search").addEventListener("input", (e) => {
    state.query = e.target.value.trim();
    renderTable();
  });
  document.querySelectorAll("#type-filter button").forEach((b) => b.addEventListener("click", () => {
    state.type = b.dataset.type;
    document.querySelectorAll("#type-filter button").forEach((x) =>
      x.setAttribute("aria-pressed", String(x === b)));
    renderTable();
  }));
  setupLocalFeatures();
}

main();
