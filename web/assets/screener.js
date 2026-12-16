// Multi-factor Stock Screener & Quality vs. Valuation Scatter Plot.

import {
  bindTips, esc, fmtMoney, fmtPct, loadScreener, renderShell, showError,
} from "./app.js";
import { scatterChart } from "./charts.js";

renderShell("screener");

const AXES = {
  glaza_pe: { label: "Glaza P/E (Price / Net Income)", fmt: (v) => `${v.toFixed(1)}×` },
  trailing_pe: { label: "Market Trailing P/E", fmt: (v) => `${v.toFixed(1)}×` },
  ev_to_ebitda: { label: "EV / EBITDA", fmt: (v) => `${v.toFixed(1)}×` },
  glaza_fcf_yield: { label: "FCF Yield", fmt: (v) => fmtPct(v, { digits: 2 }) },
  ai_composite: { label: "Composite AI Score (/10)", fmt: (v) => `${v.toFixed(1)}/10` },
  ai_delta: { label: "YoY AI Score Delta", fmt: (v) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}` },
  revenue_cagr: { label: "5Y Revenue CAGR", fmt: (v) => fmtPct(v) },
  operating_margin: { label: "Operating Margin", fmt: (v) => fmtPct(v) },
  net_margin: { label: "Net Margin", fmt: (v) => fmtPct(v) },
  roe: { label: "Return on Equity (ROE)", fmt: (v) => fmtPct(v) },
  risk_churn_pct: { label: "Item 1A Risk Churn (%)", fmt: (v) => `${v.toFixed(1)}%` },
};

const PALETTE = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "#8b5cf6", "#ec4899"];

const state = {
  sector: "all",
  minAi: "",
  maxPe: "",
  minCagr: "",
  minMargin: "",
  insider: "all",
  xAxis: "glaza_pe",
  yAxis: "ai_composite",
  sortKey: "ai_composite",
  sortDir: "desc",
  preset: "",
};

let rows = [];

function applyFilters() {
  return rows.filter((r) => {
    if (state.sector !== "all" && (r.sector || "") !== state.sector) return false;
    if (state.minAi !== "" && (r.ai_composite == null || r.ai_composite < Number(state.minAi))) return false;
    if (state.maxPe !== "" && (r.glaza_pe == null || r.glaza_pe > Number(state.maxPe))) return false;
    if (state.minCagr !== "" && (r.revenue_cagr == null || r.revenue_cagr * 100 < Number(state.minCagr))) return false;
    if (state.minMargin !== "" && (r.net_margin == null || r.net_margin * 100 < Number(state.minMargin))) return false;
    if (state.insider !== "all" && (r.insider_signal || "") !== state.insider) return false;
    return true;
  });
}

function drawScatter(filtered) {
  const sectors = [...new Set(rows.map((r) => r.sector || "Other"))];
  const colorOf = (sec) => PALETTE[sectors.indexOf(sec || "Other") % PALETTE.length];
  const xDef = AXES[state.xAxis];
  const yDef = AXES[state.yAxis];

  const legend = document.getElementById("scatter-legend");
  legend.innerHTML = sectors.map((s) =>
    `<span><i style="background:${colorOf(s)}"></i>${esc(s)}</span>`).join("");

  const maxCap = Math.max(1, ...filtered.map((r) => r.market_cap || 0));
  const points = filtered.map((r) => ({
    ticker: r.ticker,
    name: r.name,
    x: r[state.xAxis],
    y: r[state.yAxis],
    r: r.market_cap ? Math.max(5.5, Math.min(14, 5 + Math.sqrt(r.market_cap / maxCap) * 9)) : 6,
    color: colorOf(r.sector || "Other"),
    extraRows: [
      { key: "Market Cap", value: fmtMoney(r.market_cap) },
      { key: "AI Score", value: r.ai_composite != null ? `${r.ai_composite.toFixed(1)}/10` : "—" },
      { key: "Insider", value: r.insider_signal || "—" },
    ],
    note: `${r.sector || "—"} · Click dot to open profile`,
  }));

  scatterChart(document.getElementById("scatter"), {
    points,
    xLabel: xDef.label,
    yLabel: yDef.label,
    xFormat: xDef.fmt,
    yFormat: yDef.fmt,
    onClick: (p) => { location.href = `company.html?t=${encodeURIComponent(p.ticker)}`; },
    ariaLabel: `${yDef.label} vs ${xDef.label}`,
  });
}

function deltaCell(d) {
  if (d == null) return `<span class="muted">—</span>`;
  const cls = Math.abs(d) < 0.05 ? "flat" : d > 0 ? "up" : "down";
  return `<span class="delta-pill ${cls}">${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}</span>`;
}

function drawTable(filtered) {
  const sorted = [...filtered].sort((a, b) => {
    if (state.sortKey === "ticker" || state.sortKey === "sector") {
      return state.sortDir === "asc"
        ? String(a[state.sortKey] || "").localeCompare(String(b[state.sortKey] || ""))
        : String(b[state.sortKey] || "").localeCompare(String(a[state.sortKey] || ""));
    }
    const va = a[state.sortKey], vb = b[state.sortKey];
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    return state.sortDir === "asc" ? va - vb : vb - va;
  });

  const th = (k, label, align = "r") => {
    const active = state.sortKey === k;
    const ind = active ? (state.sortDir === "asc" ? " ▲" : " ▼") : "";
    return `<th class="${align}"><button type="button" class="sort-btn" data-sort="${k}">${label}${ind}</button></th>`;
  };

  document.getElementById("screener-count").textContent = `${sorted.length} of ${rows.length} companies match`;
  const html = sorted.length
    ? `<table class="data"><thead><tr>
        ${th("ticker", "Company", "l")}
        ${th("sector", "Sector", "l")}
        ${th("price", "Price")}
        ${th("market_cap", "Mkt Cap")}
        ${th("glaza_pe", "Glaza P/E")}
        ${th("glaza_fcf_yield", "FCF Yield")}
        ${th("ai_composite", "AI Score")}
        ${th("ai_delta", "YoY Δ")}
        ${th("revenue_cagr", "Rev CAGR")}
        ${th("operating_margin", "Op Margin")}
        ${th("risk_churn_pct", "10-K Churn")}
      </tr></thead><tbody>${sorted.map((r) => `<tr data-href="company.html?t=${encodeURIComponent(r.ticker)}">
        <td><a class="company-link" href="company.html?t=${encodeURIComponent(r.ticker)}">
          <span class="ticker">${esc(r.ticker)}</span> <span class="muted">${esc(r.name)}</span></a></td>
        <td class="small muted">${esc(r.sector || "—")}</td>
        <td class="r">${r.price != null ? `$${r.price.toFixed(2)}` : "—"}</td>
        <td class="r">${fmtMoney(r.market_cap)}</td>
        <td class="r">${r.glaza_pe != null ? `${r.glaza_pe.toFixed(1)}×` : "—"}</td>
        <td class="r">${r.glaza_fcf_yield != null ? fmtPct(r.glaza_fcf_yield, { digits: 2 }) : "—"}</td>
        <td class="r">${r.ai_composite != null ? `<span class="badge emerald">${r.ai_composite.toFixed(1)}/10</span>` : "—"}</td>
        <td class="r">${deltaCell(r.ai_delta)}</td>
        <td class="r">${r.revenue_cagr != null ? fmtPct(r.revenue_cagr) : "—"}</td>
        <td class="r">${r.operating_margin != null ? fmtPct(r.operating_margin) : "—"}</td>
        <td class="r">${r.risk_churn_pct != null ? `${r.risk_churn_pct.toFixed(1)}%` : "—"}</td>
      </tr>`).join("")}</tbody></table>`
    : `<div class="skeleton">No companies match the current screener filters.</div>`;

  const tbl = document.getElementById("screener-table");
  tbl.innerHTML = html;
  tbl.querySelectorAll("[data-sort]").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.sort;
    state.sortDir = state.sortKey === k ? (state.sortDir === "desc" ? "asc" : "desc") : (k === "ticker" ? "asc" : "desc");
    state.sortKey = k;
    render();
  }));
  tbl.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", (e) => {
    if (!e.target.closest("a")) location.href = tr.dataset.href;
  }));
  bindTips(tbl);
}

function render() {
  const filtered = applyFilters();
  drawScatter(filtered);
  drawTable(filtered);
}

function exportCsv() {
  const filtered = applyFilters();
  const cols = ["ticker", "name", "sector", "price", "market_cap", "glaza_pe", "glaza_fcf_yield",
    "ai_composite", "ai_delta", "revenue_cagr", "operating_margin", "net_margin", "roe", "risk_churn_pct", "insider_signal"];
  const lines = [cols.join(","), ...filtered.map((r) => cols.map((c) => JSON.stringify(r[c] ?? "")).join(","))];
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "glaza_screener.csv";
  document.body.append(a);
  a.click();
  a.remove();
}

async function main() {
  const data = await loadScreener();
  if (!data?.companies?.length) {
    showError(document.getElementById("screener-table"), new Error("Run glaza market and glaza screener-build first."));
    return;
  }
  rows = data.companies;

  const sectorSel = document.getElementById("flt-sector");
  [...new Set(rows.map((r) => r.sector).filter(Boolean))].sort().forEach((s) => {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    sectorSel.append(opt);
  });

  const xSel = document.getElementById("axis-x");
  const ySel = document.getElementById("axis-y");
  Object.entries(AXES).forEach(([k, v]) => {
    xSel.add(new Option(v.label, k, false, k === state.xAxis));
    ySel.add(new Option(v.label, k, false, k === state.yAxis));
  });

  const fltBtn = document.getElementById("screener-filter-toggle");
  const fltDrawer = document.getElementById("screener-filter-drawer");
  const countActiveFilters = () => [
    state.sector !== "all",
    state.minAi !== "",
    state.maxPe !== "",
    state.minCagr !== "",
    state.minMargin !== "",
    state.insider !== "all",
  ].filter(Boolean).length;

  const updateFilterBtn = () => {
    if (!fltBtn || !fltDrawer) return;
    const n = countActiveFilters();
    const arrow = fltDrawer.hidden ? "▾" : "▴";
    fltBtn.textContent = n ? `Filters (${n}) ${arrow}` : `Filters ${arrow}`;
  };

  fltBtn?.addEventListener("click", () => {
    const open = fltDrawer.hidden;
    fltDrawer.hidden = !open;
    fltBtn.setAttribute("aria-expanded", String(open));
    updateFilterBtn();
  });

  const syncInputs = () => {
    document.getElementById("flt-sector").value = state.sector;
    document.getElementById("flt-min-ai").value = state.minAi;
    document.getElementById("flt-max-pe").value = state.maxPe;
    document.getElementById("flt-min-cagr").value = state.minCagr;
    document.getElementById("flt-min-margin").value = state.minMargin;
    document.getElementById("flt-insider").value = state.insider;
    document.querySelectorAll("[data-preset]").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.preset === state.preset)));
    updateFilterBtn();
  };

  document.getElementById("flt-sector").addEventListener("change", (e) => { state.sector = e.target.value; state.preset = ""; syncInputs(); render(); });
  document.getElementById("flt-min-ai").addEventListener("input", (e) => { state.minAi = e.target.value; state.preset = ""; syncInputs(); render(); });
  document.getElementById("flt-max-pe").addEventListener("input", (e) => { state.maxPe = e.target.value; state.preset = ""; syncInputs(); render(); });
  document.getElementById("flt-min-cagr").addEventListener("input", (e) => { state.minCagr = e.target.value; state.preset = ""; syncInputs(); render(); });
  document.getElementById("flt-min-margin").addEventListener("input", (e) => { state.minMargin = e.target.value; state.preset = ""; syncInputs(); render(); });
  document.getElementById("flt-insider").addEventListener("change", (e) => { state.insider = e.target.value; state.preset = ""; syncInputs(); render(); });
  xSel.addEventListener("change", (e) => { state.xAxis = e.target.value; render(); });
  ySel.addEventListener("change", (e) => { state.yAxis = e.target.value; render(); });

  const PRESETS = {
    quality_value: { minAi: "6.5", maxPe: "40", minCagr: "5", minMargin: "10", xAxis: "glaza_pe", yAxis: "ai_composite" },
    improving_ai: { minAi: "6.0", maxPe: "", minCagr: "", minMargin: "", xAxis: "ai_delta", yAxis: "ai_composite" },
    high_fcf: { minAi: "", maxPe: "38", minCagr: "", minMargin: "15", xAxis: "glaza_fcf_yield", yAxis: "operating_margin" },
    high_growth: { minAi: "6.0", maxPe: "", minCagr: "15", minMargin: "", xAxis: "revenue_cagr", yAxis: "ai_composite" },
  };
  document.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
    const p = b.dataset.preset;
    state.preset = p;
    Object.assign(state, { sector: "all", minAi: "", maxPe: "", minCagr: "", minMargin: "", insider: "all" }, PRESETS[p] || {});
    xSel.value = state.xAxis;
    ySel.value = state.yAxis;
    syncInputs();
    render();
  }));
  document.getElementById("screener-reset").addEventListener("click", () => {
    Object.assign(state, { sector: "all", minAi: "", maxPe: "", minCagr: "", minMargin: "", insider: "all", preset: "" });
    syncInputs();
    render();
  });
  document.getElementById("screener-csv").addEventListener("click", exportCsv);

  fetch("/api/status", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).then((st) => {
    if (!st) return;
    const btn = document.getElementById("screener-refresh-market");
    btn.hidden = false;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "Refreshing market…";
      try {
        const res = await fetch("/api/market/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const t = await res.json();
        for (let i = 0; i < 60; i++) {
          await new Promise((r) => setTimeout(r, 1500));
          const st2 = await fetch(`/api/tasks/${encodeURIComponent(t.task_id)}`).then((x) => x.json());
          if (st2.status === "done") {
            const fresh = await loadScreener();
            if (fresh?.companies) { rows = fresh.companies; render(); }
            btn.textContent = "Refresh market data";
            btn.disabled = false;
            return;
          }
          if (st2.status === "error") throw new Error(st2.error);
        }
      } catch {
        btn.textContent = "Refresh market data";
        btn.disabled = false;
      }
    });
  }).catch(() => {});

  syncInputs();
  render();
}

main();
