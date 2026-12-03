// Company page: header, Export Markdown/CSV buttons, KPIs, charts, statements, AI measures, checks & filings.

import {
  bindTips, cellText, displayName, esc, fmtDate, fmtMoney, fmtPct, loadCard, loadIndex,
  metricTip, renderShell, showError, statementLabel, tipAttr,
} from "./app.js";
import {
  bindUnscoredActions, compositeBanner, compositeSummary, latestScoredFiling,
  loadAnalysis, loadMeasures, renderAnalysis, renderOverviewHighlights, sectionName,
  unscoredCardHtml,
} from "./analysis.js";
import { columnChart, legendHTML, lineChart } from "./charts.js";

renderShell("home");

const GROUPS = [
  ["Income statement", ["revenue", "cost_of_revenue", "gross_profit", "operating_income",
    "net_income", "eps_basic", "eps_diluted", "weighted_diluted_shares"]],
  ["Balance sheet", ["total_assets", "current_assets", "total_liabilities",
    "current_liabilities", "equity", "equity_incl_nci", "cash", "long_term_debt",
    "short_term_debt", "total_debt", "shares_outstanding"]],
  ["Cash flow", ["operating_cash_flow", "capex", "free_cash_flow"]],
  ["Ratios", ["gross_margin", "operating_margin", "net_margin", "roe", "roa",
    "debt_to_equity", "current_ratio", "revenue_yoy", "net_income_yoy"]],
];
const CHECK_NAMES = { balance_sheet: "Balance sheet", gross_profit: "Gross profit", eps: "EPS" };
const ICONS = {
  pass: `<svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor"
    stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="m3 7.5 2.5 2.5L11 4.5"/></svg>`,
  fail: `<svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor"
    stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m4 4 6 6M10 4l-6 6"/></svg>`,
  not_testable: `<svg width="14" height="14" viewBox="0 0 14 14" fill="none"
    stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
    <path d="M4 7h6"/></svg>`,
};
const STATUS_TEXT = { pass: "Pass", fail: "Fail", not_testable: "Not testable" };
const EXTERNAL = `<svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="currentColor"
  stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  <path d="M8 2h4v4M12 2 6.5 7.5M11 8.5V12H2V3h3.5"/></svg>`;

const metricOf = (fy, id) => fy.line_items[id] || fy.ratios[id];
const val = (fy, id) => {
  const m = fy && metricOf(fy, id);
  return m && m.value != null && m.status !== "not_meaningful" ? m.value : null;
};

function delta(cur, prev, kind) {
  if (cur == null || prev == null) return `<span class="delta na">No prior-year comparison</span>`;
  let d, text;
  if (kind === "pp") {
    d = cur - prev;
    text = `${d >= 0 ? "+" : "−"}${Math.abs(d * 100).toFixed(1)} pts`;
  } else {
    if (prev <= 0) return `<span class="delta na">Prior year ${fmtMoney(prev)}</span>`;
    d = cur / prev - 1;
    text = fmtPct(d, { signed: true });
  }
  const cls = Math.abs(d) < 0.0005 ? "flat" : d > 0 ? "up" : "down";
  const arrow = cls === "up" ? "▲" : cls === "down" ? "▼" : "●";
  return `<span class="delta ${cls}"><span aria-hidden="true">${arrow}</span>${text}</span>`;
}

function downloadBlob(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function buildMarkdownDossier(card, analysis, measures, labels) {
  const id = card.identity;
  const lines = [
    `# ${displayName(id.name)} (${id.ticker}) — Glaza 10-K Dossier`,
    "",
    `- **Sector:** ${id.sector || "—"}`,
    `- **SIC:** ${id.sic || "—"} (${id.sic_description || "—"})`,
    `- **CIK:** ${id.cik} (Filings CIK ${id.filings_cik})`,
    `- **Statement Type:** ${id.statement_type}`,
    "",
    "## Financial Summary",
    "",
    `| Metric | ${card.financials.map((y) => `FY${y.fiscal_year}`).join(" | ")} |`,
    `| --- | ${card.financials.map(() => "---:").join(" | ")} |`,
  ];
  for (const [, ids] of GROUPS) {
    for (const mid of ids) {
      const cells = card.financials.map((y) => cellText(metricOf(y, mid), mid));
      lines.push(`| ${labels[mid] || mid} | ${cells.join(" | ")} |`);
    }
  }
  lines.push("", "## AI Qualitative Analysis", "");
  const scoredFiling = analysis?.filings?.find((f) => f.ai_analysis?.measures?.some((m) => m.status === "scored")) || analysis?.filings?.[0];
  const mNames = Object.fromEntries(measures.map((m) => [m.id, m.name]));
  if (scoredFiling?.ai_analysis) {
    const ms = scoredFiling.ai_analysis.measures;
    const scored = ms.filter((m) => m.status === "scored");
    const avg = scored.length ? (scored.reduce((a, m) => a + m.score, 0) / scored.length).toFixed(1) : "—";
    lines.push(`**Filing:** FY${scoredFiling.fiscal_year} · **Composite Score:** ${avg}/10 · **Model:** ${scoredFiling.ai_analysis.model || "rule"}`, "");
    for (const m of ms) {
      lines.push(`### ${mNames[m.measure_id] || m.measure_id} — ${m.status === "scored" ? `${m.score}/10` : m.status}`);
      lines.push(m.summary);
      for (const e of m.evidence || []) {
        lines.push(`> "${e.quote}" — *${sectionName(e.section_id)} (chars ${e.char_start}–${e.char_end})*`);
      }
      lines.push("");
    }
  } else {
    lines.push("_No verified AI analysis exported yet._", "");
  }
  return lines.join("\n");
}

function buildCsvFinancials(card) {
  const escCsv = (v) => {
    const s = v == null ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const rows = [["ticker", "fiscal_year", "period_end", "kind", "metric", "value", "unit", "status", "tag", "source_accession"].join(",")];
  for (const y of card.financials) {
    for (const [kind, bucket] of [["line_item", y.line_items], ["ratio", y.ratios]]) {
      for (const [mid, m] of Object.entries(bucket)) {
        rows.push([
          card.identity.ticker, y.fiscal_year, y.period_end, kind, mid,
          m.value ?? "", m.unit, m.status, m.tag ?? "", m.source_accession ?? "",
        ].map(escCsv).join(","));
      }
    }
  }
  return rows.join("\n");
}

function header(card, latest) {
  const id = card.identity;
  const flag = statementLabel(id.statement_type);
  const tenk = card.filings[0];
  const meta = [
    id.sector && `${esc(id.sector)} · ${esc(id.sic_description || "")}`,
    id.exchanges.length && esc(id.exchanges.join(", ")),
    `FY${latest.fiscal_year} ended ${esc(fmtDate(latest.period_end))}`,
    id.state_of_incorporation && `Incorporated in ${esc(id.state_of_incorporation)}`,
    id.filer_category && esc(id.filer_category),
    `CIK ${id.filings_cik}`,
  ].filter(Boolean);
  const notes = [...id.notes];
  if (flag) {
    notes.push(`${displayName(id.name)} is flagged as ${flag === "Bank" ? "a bank" : "an insurer"} ` +
      `(SIC ${id.sic}). Ratios built for industrial companies, such as gross margin and the ` +
      `current ratio, are shown as n/m (not meaningful) instead of being forced.`);
  }
  return `
    <p class="small" style="margin-bottom:14px"><a href="index.html">← All companies</a></p>
    <div class="co-head">
      <div class="co-title">
        <h1>${esc(displayName(id.name))} <span class="ticker">${esc(id.ticker)}</span>
          ${flag ? `<span class="badge flag">${flag}</span>` : ""}</h1>
        <div class="co-meta">${meta.map((m) => `<span>${m}</span>`).join("")}</div>
      </div>
      <div class="co-actions">
        <button class="btn" id="export-md" type="button">Export Markdown</button>
        <button class="btn" id="export-csv" type="button">Export CSV</button>
        <a class="btn primary" href="${esc(tenk.document_url)}" target="_blank" rel="noopener">
          FY${tenk.fiscal_year ?? ""} 10-K ${EXTERNAL}</a>
        <a class="btn" target="_blank" rel="noopener"
          href="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${id.filings_cik}&type=10-K">
          All filings ${EXTERNAL}</a>
      </div>
    </div>
    ${notes.map((n) => `<div class="notice warn" style="margin-top:16px">${esc(n)}</div>`).join("")}`;
}

function kpis(latest, prev, comp, scoredFy) {
  const li = latest.line_items, ra = latest.ratios;
  const tile = (label, value, d) => `<div class="card stat">
    <span class="stat-label">${label}</span><span class="stat-value">${value}</span>${d}</div>`;
  const fcfText = ra.free_cash_flow.status === "not_meaningful" ? "n/m" : fmtMoney(ra.free_cash_flow.value);
  const aiVal = comp.avg != null ? `${comp.avg.toFixed(1)}<small style="font-size:15px;font-weight:500;color:var(--text-2)">/10</small>` : "—";
  const aiSub = comp.avg != null
    ? `<span class="delta up">${comp.scoredCount}/${comp.totalCount} scored · FY${scoredFy} →</span>`
    : `<span class="delta na">Not scored yet · Click to view →</span>`;
  return `<div class="grid grid-5" style="margin-top:24px">
    <button class="card stat stat-btn" id="kpi-ai-score" type="button">
      <span class="stat-label">Composite AI score</span>
      <span class="stat-value">${aiVal}</span>
      ${aiSub}
    </button>
    ${tile("Revenue", fmtMoney(li.revenue.value), delta(val(latest, "revenue"), val(prev, "revenue")))}
    ${tile("Net income", fmtMoney(li.net_income.value), delta(val(latest, "net_income"), val(prev, "net_income")))}
    ${tile("Net margin", fmtPct(ra.net_margin.value), delta(val(latest, "net_margin"), val(prev, "net_margin"), "pp"))}
    ${tile("Free cash flow", fcfText, ra.free_cash_flow.status === "not_meaningful"
      ? `<span class="delta na">Not meaningful for this company type</span>`
      : delta(val(latest, "free_cash_flow"), val(prev, "free_cash_flow")))}
  </div>
  <p class="small muted" style="margin-top:8px">FY${latest.fiscal_year} vs FY${prev ? prev.fiscal_year : "—"}.
    Margin changes are in percentage points.</p>`;
}

function chartCards(years) {
  const cats = years.map((y) => `FY${y.fiscal_year}`);
  const series = (defs) => defs.map(([id, name, color]) => ({
    name, color, values: years.map((y) => val(y, id)),
  })).filter((s) => s.values.some((v) => v != null));
  const charts = [
    {
      id: "chart-rev", title: "Revenue and net income", sub: "USD, by fiscal year", kind: "col",
      series: series([["revenue", "Revenue", "var(--series-1)"],
        ["net_income", "Net income", "var(--series-2)"]]), fmt: fmtMoney,
    },
    {
      id: "chart-margin", title: "Margins", sub: "Share of revenue", kind: "line",
      series: series([["gross_margin", "Gross", "var(--series-1)"],
        ["operating_margin", "Operating", "var(--series-2)"],
        ["net_margin", "Net", "var(--series-3)"]]), fmt: (v) => fmtPct(v),
      axis: (v) => fmtPct(v, { digits: 0 }),
    },
    {
      id: "chart-cash", title: "Cash generation", sub: "USD, by fiscal year", kind: "col",
      series: series([["operating_cash_flow", "Operating cash flow", "var(--series-1)"],
        ["free_cash_flow", "Free cash flow", "var(--series-3)"]]), fmt: fmtMoney,
    },
  ];
  const expected = { "chart-rev": 2, "chart-margin": 3, "chart-cash": 2 };
  for (const c of charts) {
    if (c.series.length === 1) c.sub += ` · ${c.series[0].name} only`;
    if (c.series.length && c.series.length < expected[c.id]) {
      c.sub += "; the others are not meaningful or not reported for this company";
    }
  }
  const html = `<div class="grid grid-3">${charts.map((c) => `
    <section class="card chart-card">
      <header><h3>${c.title}</h3><p>${c.sub}</p></header>
      ${legendHTML(c.series, c.kind === "line" ? "line" : "box")}
      <div class="chart" id="${c.id}">${c.series.length ? "" :
        `<div class="skeleton">Not reported or not meaningful for this company.</div>`}</div>
    </section>`).join("")}</div>`;
  return { html, charts, cats };
}

function drawCharts({ charts, cats }) {
  for (const c of charts) {
    if (!c.series.length) continue;
    const el = document.getElementById(c.id);
    const opts = {
      categories: cats, series: c.series, format: c.fmt, axisFormat: c.axis || c.fmt,
      height: 240, ariaLabel: `${c.title} by fiscal year`,
    };
    (c.kind === "line" ? lineChart : columnChart)(el, opts);
  }
}

function statements(years, labels) {
  const head = `<tr><th>USD unless stated</th>${years.map((y) =>
    `<th class="r">FY${y.fiscal_year}<br><span class="muted" style="font-weight:500">
      ${esc(fmtDate(y.period_end))}</span></th>`).join("")}</tr>`;
  const body = GROUPS.map(([group, ids]) =>
    `<tr class="group"><td colspan="${years.length + 1}">${group}</td></tr>` +
    ids.map((id) => `<tr><td>${esc(labels[id] || id)}</td>${years.map((y) => {
      const m = metricOf(y, id);
      const cls = m.status === "not_meaningful" ? "nm" : m.value == null ? "missing" : "";
      const mark = m.status === "derived" ? `<span class="cell-mark" aria-label="derived">d</span>` : "";
      return `<td class="r ${cls}" ${tipAttr(metricTip(labels[id] || id, y.fiscal_year, m))}>
        ${esc(cellText(m, id))}${mark}</td>`;
    }).join("")}</tr>`).join("")).join("");
  return `<div class="card"><div class="table-wrap"><table class="data">
    <thead>${head}</thead><tbody>${body}</tbody></table></div></div>
    <p class="small muted" style="margin-top:10px">Hover or tab to any number to see its XBRL
      tag and source filing. <b>d</b> = derived from other reported lines · <b>n/m</b> = not
      meaningful for this company type · <b>—</b> = not reported in XBRL.</p>`;
}

function checks(card) {
  const rows = card.checks.slice().sort((a, b) => b.fiscal_year - a.fiscal_year ||
    a.name.localeCompare(b.name));
  return `<div class="card card-pad"><div class="check-list">${rows.map((c) => `<div>
    <span class="status ${c.status}">${ICONS[c.status]}${STATUS_TEXT[c.status]}</span>
    <span><b>${CHECK_NAMES[c.name] || c.name}</b> <span class="muted">· FY${c.fiscal_year}</span></span>
    <span class="muted">${esc(c.detail)}</span></div>`).join("")}</div></div>`;
}

function filings(card) {
  return `<div class="card card-pad filing-list">${card.filings.map((f) => `
    <a href="${esc(f.document_url)}" target="_blank" rel="noopener">
      <span><b>${esc(f.form)} · FY${f.fiscal_year ?? "?"}</b>
        <span class="muted"> period ended ${esc(fmtDate(f.report_date))}</span>
        ${f.has_amendment ? `<span class="badge" style="margin-left:6px">amended</span>` : ""}</span>
      <span class="muted small">Filed ${esc(fmtDate(f.filing_date))} · ${esc(f.accession_number)} ${EXTERNAL}</span>
    </a>`).join("")}</div>`;
}

async function main() {
  const app = document.getElementById("app");
  const ticker = (new URLSearchParams(location.search).get("t") || "AAPL").toUpperCase();
  let index, card, analysis, measures, apiStatus;
  try {
    [index, card, analysis, measures, apiStatus] = await Promise.all([
      loadIndex(),
      loadCard(ticker),
      loadAnalysis(ticker),
      loadMeasures(),
      fetch("/api/status", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]);
  } catch (err) {
    showError(app, err, { ticker });
    return;
  }
  const labels = Object.fromEntries(index.metrics.map((m) => [m.id, m.label]));
  const years = card.financials;
  const latest = years.at(-1), prev = years.at(-2);
  const scoredFiling = latestScoredFiling(analysis);
  const comp = compositeSummary(measures, scoredFiling);
  document.title = `${displayName(card.identity.name)} (${card.identity.ticker}) · Glaza`;

  const charts = chartCards(years);
  const bannerHtml = comp.scoredItems.length
    ? compositeBanner(measures, scoredFiling)
    : unscoredCardHtml(card.identity.ticker, apiStatus);
  const aiSub = comp.scoredItems.length
    ? "Click any verified quote to open its surrounding 10-K context."
    : "Qualitative scoring runs locally or via scheduled queue — XBRL data is ready.";
  const aiCountLabel = comp.scoredItems.length ? `${comp.scoredCount}/${comp.totalCount}` : "0";

  app.innerHTML = `
    ${header(card, latest)}
    ${kpis(latest, prev, comp, scoredFiling?.fiscal_year ?? latest.fiscal_year)}
    <nav class="tab-bar" role="tablist" aria-label="Company sections">
      <button type="button" class="tab-btn" role="tab" data-tab="overview" aria-selected="true">Overview</button>
      <button type="button" class="tab-btn" role="tab" data-tab="ai" aria-selected="false">AI Scores <span class="tab-count">${aiCountLabel}</span></button>
      <button type="button" class="tab-btn" role="tab" data-tab="financials" aria-selected="false">Financials</button>
      <button type="button" class="tab-btn" role="tab" data-tab="checks" aria-selected="false">Filings &amp; Checks</button>
    </nav>

    <section class="section" data-panel="overview" style="margin-top:20px">
      ${bannerHtml}
      <div id="overview-highlights"></div>
      <div class="section-head" style="margin-top:24px"><h2>${years.length}-year trends</h2>
        <p>Computed from XBRL facts. Hover a chart for exact values.</p></div>
      ${charts.html}
    </section>

    <section class="section" data-panel="ai" hidden style="margin-top:20px">
      <div class="section-head"><h2>AI analysis of the 10-K text</h2>
        <p>${aiSub}</p></div>
      <div id="analysis"></div>
    </section>

    <section class="section" data-panel="financials" hidden style="margin-top:20px">
      <div class="section-head"><h2>Financial statements</h2>
        <p>Annual values from 10-K filings; restated figures use the newest filing.</p></div>
      ${statements(years, labels)}
    </section>

    <section class="section grid grid-2" data-panel="checks" hidden style="margin-top:20px">
      <div><div class="section-head"><h2>Data checks</h2></div>${checks(card)}</div>
      <div><div class="section-head"><h2>Source filings</h2></div>${filings(card)}</div>
    </section>`;

  const TABS = new Set(["overview", "ai", "financials", "checks"]);
  const activateTab = (tab, updateHash = true) => {
    const next = TABS.has(tab) ? tab : "overview";
    app.querySelectorAll("[data-tab]").forEach((b) =>
      b.setAttribute("aria-selected", String(b.dataset.tab === next)));
    app.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== next; });
    if (updateHash) history.replaceState(null, "", `#${next}`);
  };

  const initialTab = (location.hash || "#overview").replace("#", "");
  activateTab(initialTab, false);

  drawCharts(charts);
  if (comp.scoredItems.length) {
    renderOverviewHighlights(
      document.getElementById("overview-highlights"),
      analysis,
      measures,
      scoredFiling,
      { onJumpAi: () => activateTab("ai") },
    );
  } else {
    bindUnscoredActions(app.querySelector('[data-panel="overview"]'), card.identity.ticker, apiStatus);
  }
  renderAnalysis(document.getElementById("analysis"), analysis, measures, {
    ticker: card.identity.ticker,
    apiStatus,
  });
  bindTips(app);

  app.querySelectorAll("[data-tab]").forEach((b) =>
    b.addEventListener("click", () => activateTab(b.dataset.tab)));
  document.getElementById("kpi-ai-score")?.addEventListener("click", () => activateTab("ai"));

  document.getElementById("export-md")?.addEventListener("click", () => {
    downloadBlob(`${card.identity.ticker}_glaza_dossier.md`,
      buildMarkdownDossier(card, analysis, measures, labels), "text/markdown;charset=utf-8");
  });
  document.getElementById("export-csv")?.addEventListener("click", () => {
    downloadBlob(`${card.identity.ticker}_financials.csv`,
      buildCsvFinancials(card), "text/csv;charset=utf-8");
  });
}

main();
