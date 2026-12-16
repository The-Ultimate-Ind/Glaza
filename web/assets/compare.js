// Compare page: 2-4 companies, horizontal bar panels + full financials & AI scores table.

import {
  bindTips, cellText, displayName, esc, fmtDate, fmtMoney, fmtPct, fmtValue,
  loadCard, loadIndex, loadMarket, loadSecDirectory, metricTip, renderShell,
  searchSecItems, showError, tipAttr,
} from "./app.js";
import { aiDeltaPill, compositeSummary, loadAnalysis, loadMeasures, scoreChip } from "./analysis.js";
import { openChatDrawer } from "./chat.js";
import { hbarChart } from "./charts.js";

renderShell("compare");

const MAX = 4;
const SLOTS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];
const PANELS = ["revenue", "revenue_yoy", "net_margin", "gross_margin", "operating_margin",
  "roe", "roa", "debt_to_equity", "current_ratio", "free_cash_flow"];
const TABLE_ROWS = ["revenue", "gross_profit", "operating_income", "net_income", "eps_diluted",
  "total_assets", "total_liabilities", "equity", "cash", "total_debt", "operating_cash_flow",
  "capex", ...PANELS.filter((id) => id !== "revenue")];

let index, labels, measures = [], marketMap = {};
const cards = new Map();
const analyses = new Map();
const slotOf = new Map();

const metricOf = (card, id) => {
  const fy = card.financials.at(-1);
  return fy.line_items[id] || fy.ratios[id];
};

function selected() { return [...slotOf.keys()]; }

function setUrl() {
  const url = new URL(location.href);
  url.searchParams.set("t", selected().join(","));
  history.replaceState(null, "", url);
}

function renderPicker() {
  const full = slotOf.size >= MAX;
  document.getElementById("picker").innerHTML = index.companies.map((c) => {
    const on = slotOf.has(c.ticker);
    return `<button type="button" class="chip" data-t="${esc(c.ticker)}" aria-pressed="${on}"
      ${!on && full ? "disabled" : ""} title="${esc(displayName(c.name))}">
      ${on ? `<span class="swatch" style="background:${SLOTS[slotOf.get(c.ticker)]}"></span>` : ""}
      ${esc(c.ticker)}</button>`;
  }).join("");
  document.getElementById("pick-note").textContent =
    `${slotOf.size} of ${MAX} selected${slotOf.size < 2 ? " · pick at least 2" : ""}`;
  document.querySelectorAll("#picker .chip").forEach((b) => b.addEventListener("click", () => {
    toggle(b.dataset.t);
  }));
}

async function toggle(ticker) {
  if (slotOf.has(ticker)) {
    slotOf.delete(ticker);
  } else if (slotOf.size < MAX) {
    const used = new Set(slotOf.values());
    slotOf.set(ticker, [0, 1, 2, 3].find((s) => !used.has(s)));
  }
  setUrl();
  renderPicker();
  await render();
}

async function render() {
  const tickers = selected();
  await Promise.all(tickers.filter((t) => !cards.has(t)).map(async (t) => {
    cards.set(t, await loadCard(t));
    analyses.set(t, await loadAnalysis(t));
  }));
  const chosen = tickers.map((t) => ({ t, card: cards.get(t), color: SLOTS[slotOf.get(t)] }));

  document.getElementById("legend").innerHTML = chosen.map((c) =>
    `<span><i style="background:${c.color}"></i>${esc(displayName(c.card.identity.name))}
      <span class="muted">FY${c.card.financials.at(-1).fiscal_year}</span></span>`).join("");

  const panels = document.getElementById("panels");
  panels.innerHTML = PANELS.map((id) => `<section class="card chart-card">
      <header><h3>${esc(labels[id].label)}</h3><p>${esc(shortDef(id))}</p></header>
      <div class="chart" id="p-${id}" style="min-height:0"></div></section>`).join("");
  for (const id of PANELS) {
    const unit = labels[id].unit;
    hbarChart(document.getElementById(`p-${id}`), {
      metricLabel: labels[id].label,
      format: (v) => fmtValue(v, unit, id),
      ariaLabel: `${labels[id].label} by company`,
      items: chosen.map((c) => {
        const m = metricOf(c.card, id);
        const nm = m.status === "not_meaningful";
        return {
          label: c.t, color: c.color, value: nm ? null : m.value,
          missingText: nm ? "n/m" : "not reported", note: m.note || undefined,
        };
      }),
    });
  }

  const head = `<tr><th>Latest fiscal year</th>${chosen.map((c) => {
    const fy = c.card.financials.at(-1);
    return `<th class="r"><span style="display:inline-flex;gap:6px;align-items:center">
      <i style="width:10px;height:10px;border-radius:3px;background:${c.color};display:inline-block"></i>
      ${esc(c.t)}</span><br><span class="muted" style="font-weight:500">FY${fy.fiscal_year} ·
      ${esc(fmtDate(fy.period_end))}</span></th>`;
  }).join("")}</tr>`;
  const body = TABLE_ROWS.map((id) => `<tr><td>${esc(labels[id].label)}</td>${chosen.map((c) => {
    const m = metricOf(c.card, id);
    const cls = m.status === "not_meaningful" ? "nm" : m.value == null ? "missing" : "";
    return `<td class="r ${cls}" ${tipAttr(metricTip(labels[id].label,
      c.card.financials.at(-1).fiscal_year, m))}>${esc(cellText(m, id))}</td>`;
  }).join("")}</tr>`).join("") + marketRows(chosen) + aiRows(chosen);
  const table = document.getElementById("table");
  table.innerHTML = chosen.length
    ? `<table class="data"><thead>${head}</thead><tbody>${body}</tbody></table>`
    : `<div class="skeleton">Select companies above.</div>`;
  bindTips(table);
}

function marketRows(chosen) {
  const specs = [
    ["Share price", (q) => (q?.price != null ? `$${q.price.toFixed(2)}` : "—")],
    ["Market cap", (q) => fmtMoney(q?.market_cap)],
    ["Glaza P/E", (q) => (q?.glaza_pe != null ? `${q.glaza_pe.toFixed(1)}×` : "—")],
    ["EV / EBITDA", (q) => (q?.ev_to_ebitda != null ? `${q.ev_to_ebitda.toFixed(1)}×` : "—")],
    ["FCF yield", (q) => (q?.glaza_fcf_yield != null ? fmtPct(q.glaza_fcf_yield, { digits: 2 }) : "—")],
  ];
  const head = `<tr class="group"><td colspan="${chosen.length + 1}">Market valuation (yfinance + Glaza XBRL)</td></tr>`;
  return head + specs.map(([label, fn]) =>
    `<tr><td>${label}</td>${chosen.map((c) => `<td class="r">${esc(fn(marketMap[c.t]))}</td>`).join("")}</tr>`
  ).join("");
}

function aiRows(chosen) {
  const head = `<tr class="group"><td colspan="${chosen.length + 1}">AI measures, latest fiscal year
    (0 to 10, 10 = most favorable / lowest risk)</td></tr>`;
  const on = measures.filter((m) => m.enabled);
  const scoredOf = (t) => (analyses.get(t)?.filings || []).filter(
    (f) => f.ai_analysis?.measures?.some((m) => m.status === "scored")
  );
  const comp = `<tr><td><b>Composite AI Score</b></td>${chosen.map((c) => {
    const sf = scoredOf(c.t);
    const filing = sf[0];
    const prior = sf[1];
    const curS = compositeSummary(on, filing);
    if (!curS.scoredCount) return `<td class="r"><span class="badge">Not scored yet</span></td>`;
    const prevS = prior ? compositeSummary(on, prior) : null;
    const dHtml = prevS?.avg != null ? ` ${aiDeltaPill(curS.avg, prevS.avg)}` : "";
    return `<td class="r"><span class="badge emerald">${curS.avg.toFixed(1)}/10 · ${curS.scoredCount}/${on.length}</span>${dHtml}</td>`;
  }).join("")}</tr>`;
  return head + comp + on.map((m) => `<tr><td>${esc(m.name)}</td>${chosen.map((c) => {
    const filing = analyses.get(c.t)?.filings?.find((f) => f.ai_analysis?.measures?.some((x) => x.status === "scored"))
      || analyses.get(c.t)?.filings?.[0];
    const r = filing?.ai_analysis?.measures.find((x) => x.measure_id === m.id);
    return `<td class="r">${scoreChip(r?.status || "pending", r?.score)}</td>`;
  }).join("")}</tr>`).join("");
}

function shortDef(id) {
  return {
    revenue: "USD, latest fiscal year",
    revenue_yoy: "Change vs prior fiscal year",
    net_margin: "Net income / revenue",
    gross_margin: "Gross profit / revenue",
    operating_margin: "Operating income / revenue",
    roe: "Net income / average equity",
    roa: "Net income / average assets",
    debt_to_equity: "Total debt / equity",
    current_ratio: "Current assets / current liabilities",
    free_cash_flow: "Operating cash flow - capex, USD",
  }[id];
}

async function main() {
  let marketData;
  try {
    [index, measures, marketData] = await Promise.all([loadIndex(), loadMeasures(), loadMarket()]);
  } catch (err) {
    showError(document.getElementById("panels"), err);
    return;
  }
  marketMap = marketData?.companies || {};
  labels = Object.fromEntries(index.metrics.map((m) => [m.id, m]));
  const known = new Set(index.companies.map((c) => c.ticker));
  const fromUrl = (new URLSearchParams(location.search).get("t") || "")
    .split(",").map((s) => s.trim().toUpperCase()).filter((t) => known.has(t));
  const start = fromUrl.length ? fromUrl : ["AAPL", "MSFT", "NVDA"];
  start.slice(0, MAX).forEach((t, i) => slotOf.set(t, i));
  document.getElementById("open-ask-compare")?.addEventListener("click", () => {
    const sel = selected();
    openChatDrawer({
      title: `Compare ${sel.join(" vs ")}`,
      tickers: sel,
      mode: "compare",
      suggestions: [
        `Compare ${sel.join(", ")} supply-chain and geopolitical risks.`,
        `Which of ${sel.join(", ")} has stronger cash generation and valuation?`,
      ],
    });
  });

  const cInput = document.getElementById("compare-any-ticker");
  const cHits = document.getElementById("compare-sec-hits");
  cInput?.addEventListener("input", async () => {
    const q = cInput.value.trim();
    if (!q) { cHits.hidden = true; cHits.innerHTML = ""; return; }
    const items = await loadSecDirectory();
    const hits = searchSecItems(items, q, known, 6);
    cHits.hidden = false;
    cHits.innerHTML = hits.length
      ? `<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
          ${hits.map((h) => h.inWatch
            ? `<button type="button" class="chip" data-pick-watch="${esc(h.ticker)}">${esc(h.ticker)} · Toggle compare</button>`
            : `<a class="btn sm" href="company.html?t=${encodeURIComponent(h.ticker)}">${esc(h.ticker)} · Load from SEC →</a>`
          ).join("")}</div>`
      : `<span class="small muted">No SEC ticker match for “${esc(q)}”.</span>`;
    cHits.querySelectorAll("[data-pick-watch]").forEach((b) => b.addEventListener("click", () => {
      toggle(b.dataset.pickWatch);
      cInput.value = "";
      cHits.hidden = true;
    }));
  });

  renderPicker();
  await render();
}

main();
