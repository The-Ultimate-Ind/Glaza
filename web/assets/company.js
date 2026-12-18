// Company page: header, Export Markdown/CSV buttons, KPIs, charts, statements, AI measures, checks & filings.

import {
  bindTips, cellText, displayName, esc, fmtDate, fmtMoney, fmtPct, loadCard, loadDiff,
  loadIndex, loadInsiders, loadMarket, loadQuarterly, loadSecDirectory, metricTip,
  renderShell, showError, statementLabel, tipAttr,
} from "./app.js";
import {
  aiDeltaPill, bindUnscoredActions, compositeBanner, compositeSummary, latestScoredFiling,
  loadAnalysis, loadMeasures, renderAnalysis, renderOverviewHighlights, sectionName,
  unscoredCardHtml,
} from "./analysis.js";
import { openChatDrawer } from "./chat.js";
import { columnChart, legendHTML, lineChart } from "./charts.js";
import { openSettingsModal } from "./settings.js";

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

function header(card, latest, apiStatus) {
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
    <p class="small" style="margin-bottom:14px"><a href="dashboard.html">← Back to Dashboard</a></p>
    <div class="co-head">
      <div class="co-title">
        <h1>${esc(displayName(id.name))} <span class="ticker">${esc(id.ticker)}</span>
          ${flag ? `<span class="badge flag">${flag}</span>` : ""}</h1>
        <div class="co-meta">${meta.map((m) => `<span>${m}</span>`).join("")}</div>
      </div>
      <div class="co-actions">
        <button class="btn primary" id="open-ask-company" type="button">Ask 10-K AI</button>
        ${apiStatus ? `<button class="btn" id="watchlist-toggle" type="button" title="Click twice to remove from Watchlist">In Watchlist ✓</button>` : ""}
        <button class="btn" id="export-md" type="button">Export Markdown</button>
        <button class="btn" id="export-csv" type="button">Export CSV</button>
        <a class="btn" href="${esc(tenk.document_url)}" target="_blank" rel="noopener">
          FY${tenk.fiscal_year ?? ""} 10-K ${EXTERNAL}</a>
        <a class="btn" target="_blank" rel="noopener"
          href="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${id.filings_cik}&type=10-K">
          All filings ${EXTERNAL}</a>
      </div>
    </div>
    ${notes.map((n) => `<div class="notice warn" style="margin-top:16px">${esc(n)}</div>`).join("")}`;
}

function kpis(latest, prev, comp, priorComp, scoredFy, priorFy) {
  const li = latest.line_items, ra = latest.ratios;
  const tile = (label, value, d) => `<div class="card stat">
    <span class="stat-label">${label}</span><span class="stat-value">${value}</span>${d}</div>`;
  const fcfText = ra.free_cash_flow.status === "not_meaningful" ? "n/m" : fmtMoney(ra.free_cash_flow.value);
  const deltaBadge = priorComp?.avg != null && comp.avg != null ? ` ${aiDeltaPill(comp.avg, priorComp.avg)}` : "";
  const aiVal = comp.avg != null
    ? `${comp.avg.toFixed(1)}<small style="font-size:15px;font-weight:500;color:var(--text-2)">/10</small>${deltaBadge}`
    : "—";
  const aiSub = comp.avg != null
    ? `<span class="delta up">${comp.scoredCount}/${comp.totalCount} scored · FY${scoredFy}${priorFy ? ` vs FY${priorFy}` : ""} →</span>`
    : `<span class="delta na">Not scored yet · Click to view →</span>`;
  return `<div class="grid grid-5" style="margin-top:24px">
    <button class="card stat stat-btn" id="kpi-ai-score" type="button">
      <span class="stat-label">Composite AI score</span>
      <span class="stat-value" style="display:flex;align-items:baseline;gap:6px;flex-wrap:wrap">${aiVal}</span>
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

function marketStrip(mq) {
  if (!mq) return "";
  const chg = mq.change_pct != null ? fmtPct(mq.change_pct, { digits: 2, signed: true }) : "—";
  const rng = (mq.week52_low != null && mq.week52_high != null)
    ? `$${mq.week52_low.toFixed(0)}–$${mq.week52_high.toFixed(0)}` : "—";
  const kvs = [
    ["Share Price", mq.price != null ? `$${mq.price.toFixed(2)} (${chg})` : "—"],
    ["Market Cap", fmtMoney(mq.market_cap)],
    ["Glaza P/E", mq.glaza_pe != null ? `${mq.glaza_pe.toFixed(1)}×` : "—"],
    ["EV / EBITDA", mq.ev_to_ebitda != null ? `${mq.ev_to_ebitda.toFixed(1)}×` : "—"],
    ["FCF Yield", mq.glaza_fcf_yield != null ? fmtPct(mq.glaza_fcf_yield, { digits: 2 }) : "—"],
    ["52W Range", rng],
  ];
  return `<div class="market-strip">${kvs.map(([k, v]) => `<div class="market-kv"><span>${k}</span><b>${esc(v)}</b></div>`).join("")}</div>`;
}

function renderPriceCard(mq) {
  if (!mq?.history?.length) return "";
  return `<section class="card chart-card" style="margin-top:16px">
    <header><h3>1-Year Share Price</h3><p>Weekly closes (${esc(mq.currency || "USD")}, yfinance)</p></header>
    <div class="chart" id="chart-price" style="min-height:220px"></div>
  </section>`;
}

function renderDiffPanel(diff) {
  if (!diff?.available) {
    return `<div class="card card-pad"><p class="muted">${esc(diff?.reason || "Run glaza diff locally to compute YoY 10-K comparison.")}</p></div>`;
  }
  const renderSegs = (segs) => segs.map(([kind, txt]) => {
    if (kind === "del") return `<del class="diff-del">${esc(txt)}</del>`;
    if (kind === "ins") return `<ins class="diff-ins">${esc(txt)}</ins>`;
    return esc(txt);
  }).join(" ");

  const renderSection = (sid, label) => {
    const s = diff.sections?.[sid];
    if (!s) return `<p class="muted">${label} not present in both filings.</p>`;
    const c = s.counts;
    return `<div style="display:grid;gap:14px">
      <div class="grid grid-4">
        <div class="card stat"><span class="stat-label">Section churn</span><span class="stat-value">${c.churn_pct}%</span><span class="small muted">FY${diff.previous_fiscal_year} → FY${diff.current_fiscal_year}</span></div>
        <div class="card stat"><span class="stat-label">Added paragraphs</span><span class="stat-value" style="color:var(--good-text)">+${c.added}</span></div>
        <div class="card stat"><span class="stat-label">Modified paragraphs</span><span class="stat-value" style="color:var(--accent-text)">${c.modified}</span></div>
        <div class="card stat"><span class="stat-label">Removed paragraphs</span><span class="stat-value" style="color:var(--critical-text)">−${c.removed}</span></div>
      </div>
      ${s.added.length ? `<div class="card card-pad diff-col"><h3>Newly Added (${s.added.length}${c.added > s.added.length ? ` of ${c.added}` : ""})</h3>
        ${s.added.map((x) => `<div class="diff-item added">${esc(x.text)}</div>`).join("")}</div>` : ""}
      ${s.modified.length ? `<div class="card card-pad diff-col"><h3>Materially Modified (${s.modified.length})</h3>
        ${s.modified.map((m) => `<div class="diff-item modified"><div class="small muted" style="margin-bottom:4px">Similarity ${Math.round(m.similarity * 100)}%</div>${renderSegs(m.segments)}</div>`).join("")}</div>` : ""}
      ${s.removed.length ? `<div class="card card-pad diff-col"><h3>Removed / Retired (${s.removed.length}${c.removed > s.removed.length ? ` of ${c.removed}` : ""})</h3>
        ${s.removed.map((x) => `<div class="diff-item removed">${esc(x.text)}</div>`).join("")}</div>` : ""}
    </div>`;
  };

  return `<div class="toolbar">
      <div class="seg" role="group" aria-label="Diff section">
        <button type="button" data-diff-sec="item_1a" aria-pressed="true">Item 1A · Risk Factors</button>
        <button type="button" data-diff-sec="item_7" aria-pressed="false">Item 7 · MD&amp;A</button>
      </div>
      <span class="small muted">FY${diff.previous_fiscal_year} vs FY${diff.current_fiscal_year} · Deterministic paragraph diff</span>
    </div>
    <div id="diff-sec-1a">${renderSection("item_1a", "Item 1A")}</div>
    <div id="diff-sec-7" hidden>${renderSection("item_7", "Item 7")}</div>`;
}

function renderQuarterlyBlock(qData, labels) {
  if (!qData?.quarters?.length) {
    return `<div class="card card-pad"><p class="muted">No 10-Q quarterly data exported. Run <code>glaza quarterly</code> locally.</p></div>`;
  }
  const qs = qData.quarters;
  const rows = [
    ["revenue", "Revenue"], ["gross_profit", "Gross profit"], ["operating_income", "Operating income"],
    ["net_income", "Net income"], ["eps_diluted", "EPS, diluted"], ["operating_cash_flow", "Operating cash flow"],
    ["free_cash_flow", "Free cash flow"], ["gross_margin", "Gross margin"], ["operating_margin", "Operating margin"],
    ["net_margin", "Net margin"], ["revenue_yoy_q", "Revenue YoY (Q vs Q-4)"], ["net_income_yoy_q", "Net income YoY (Q vs Q-4)"],
  ];
  const metric = (q, k) => q.line_items?.[k] || q.ratios?.[k];
  const head = `<tr><th>Quarterly (10-Q)</th>${qs.map((q) =>
    `<th class="r">${esc(q.label)}<br><span class="muted" style="font-weight:500">${esc(fmtDate(q.period_end))}</span></th>`).join("")}</tr>`;
  const body = rows.map(([k, lbl]) => `<tr><td>${esc(labels[k] || lbl)}</td>${qs.map((q) => {
    const m = metric(q, k);
    return `<td class="r">${esc(cellText(m, k))}</td>`;
  }).join("")}</tr>`).join("");
  return `<div class="card chart-card" style="margin-bottom:16px">
      <header><h3>Quarterly Revenue &amp; Net Income</h3><p>Standalone 10-Q quarters (old → new)</p></header>
      <div class="chart" id="chart-quarterly" style="min-height:220px"></div>
    </div>
    <div class="card"><div class="table-wrap"><table class="data"><thead>${head}</thead><tbody>${body}</tbody></table></div></div>`;
}

function renderInsidersBlock(ins, ticker, apiStatus) {
  if (!ins) {
    return `<div class="card card-pad"><p class="muted">Run <code>glaza insiders</code> to export SEC Form 4 insider filings.</p></div>`;
  }
  const sigCls = ins.signal === "Net Buying" ? "buy" : ins.signal === "Net Selling" ? "sell" : "";
  const actionHtml = apiStatus
    ? `<div class="co-actions">
        <button type="button" class="btn primary sm" id="fetch-insiders-btn">Fetch Form 4 XML details</button>
        ${!apiStatus.sec_email_configured ? `<button type="button" class="btn sm" id="insiders-open-settings">Set SEC Contact Email</button>` : ""}
        <span class="small muted" id="insiders-fetch-status"></span>
      </div>`
    : "";

  const txTable = ins.transactions?.length
    ? `<div class="card"><div class="table-wrap"><table class="data"><thead><tr>
        <th>Date</th><th>Insider</th><th>Role</th><th>Code</th><th class="r">Shares</th><th class="r">Price</th><th class="r">Value</th><th>Filing</th>
      </tr></thead><tbody>${ins.transactions.map((t) => {
        const kind = t.code === "P" ? `<span class="badge buy">Buy (P)</span>`
          : t.code === "S" ? `<span class="badge sell">Sale (S)</span>`
          : `<span class="badge">${esc(t.code || "—")}</span>`;
        return `<tr>
          <td>${esc(fmtDate(t.transaction_date))}</td>
          <td><b>${esc(t.insider)}</b></td>
          <td class="small muted">${esc(t.role)}</td>
          <td>${kind}</td>
          <td class="r">${t.shares != null ? t.shares.toLocaleString("en-US") : "—"}</td>
          <td class="r">${t.price != null ? `$${t.price.toFixed(2)}` : "—"}</td>
          <td class="r">${fmtMoney(t.value_usd)}</td>
          <td><a href="${esc(t.sec_url)}" target="_blank" rel="noopener" class="small">XML ${EXTERNAL}</a></td>
        </tr>`;
      }).join("")}</tbody></table></div></div>`
    : `<div class="card card-pad" style="display:grid;gap:12px">
        <p class="small muted">${ins.filings_checked || 0} recent Form 4 filings detected in EDGAR submissions for ${esc(ticker)}. Click <b>Fetch Form 4 XML details</b> locally (with SEC Contact Email set) to parse share prices and dollar buy/sell totals.</p>
        ${ins.recent_filings?.length ? `<div class="filing-list">${ins.recent_filings.slice(0, 8).map((f) => `<a href="${esc(f.sec_url)}" target="_blank" rel="noopener"><span><b>Form 4</b> · Filed ${esc(fmtDate(f.filing_date))}</span><span class="small muted">${esc(f.accession)} ${EXTERNAL}</span></a>`).join("")}</div>` : ""}
      </div>`;

  return `<div style="display:grid;gap:16px">
    <div class="grid grid-4">
      <div class="card stat"><span class="stat-label">12M Insider Signal</span><span class="stat-value"><span class="badge ${sigCls}">${esc(ins.signal || "—")}</span></span><span class="small muted">${ins.xml_fetched || 0} XML filings parsed</span></div>
      <div class="card stat"><span class="stat-label">Open-Market Buys</span><span class="stat-value" style="color:var(--good-text)">${fmtMoney(ins.open_market_buys_usd)}</span><span class="small muted">${ins.buy_count || 0} trade(s)</span></div>
      <div class="card stat"><span class="stat-label">Open-Market Sells</span><span class="stat-value" style="color:var(--critical-text)">${fmtMoney(ins.open_market_sells_usd)}</span><span class="small muted">${ins.sell_count || 0} trade(s)</span></div>
      <div class="card stat"><span class="stat-label">Net Open Market</span><span class="stat-value">${fmtMoney(ins.net_open_market_usd)}</span></div>
    </div>
    ${actionHtml}
    ${txTable}
  </div>`;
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

async function handleMissingCompany(app, ticker, err) {
  if (!/\b404\b/.test(err?.message || "")) {
    showError(app, err, { ticker });
    return;
  }
  const [dirItems, apiStatus] = await Promise.all([
    loadSecDirectory(),
    fetch("/api/status", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
  ]);
  const hit = dirItems.find((row) => row[0] === ticker);
  const coName = hit ? displayName(hit[1]) : ticker;
  const cik = hit ? hit[2] : null;
  document.title = `${coName} (${ticker}) · Glaza`;

  if (!apiStatus) {
    app.innerHTML = `<div class="card card-pad" style="display:grid;gap:12px;max-width:620px;margin-top:20px">
      <span class="eyebrow">SEC EDGAR Directory Match</span>
      <h2>${esc(coName)} <span class="ticker">${esc(ticker)}</span></h2>
      <p class="muted">${hit
        ? `Listed in SEC EDGAR (CIK ${String(cik).padStart(10, "0")}) and ready for on-demand 10-K analysis. This static preview only bundles exported Watchlist companies.`
        : `Not found in the bundled static snapshot.`}</p>
      <p class="small muted">Run <code>.venv/bin/glaza serve</code> locally and open this same URL to automatically download, extract 5Y XBRL, 10-Q quarters, market multiples, YoY Risk Diff, and AI scores.</p>
      <div class="co-actions">
        <a class="btn primary sm" href="dashboard.html">← Back to Dashboard</a>
        ${cik ? `<a class="btn sm" target="_blank" rel="noopener" href="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${cik}&type=10-K">SEC EDGAR filings ${EXTERNAL}</a>` : ""}
      </div>
    </div>`;
    return;
  }

  const runOnDemand = async () => {
    const statusLine = document.getElementById("ondemand-progress");
    const errEl = document.getElementById("ondemand-error");
    errEl.textContent = "";
    statusLine.textContent = `Starting Stage 1 fast load for ${ticker}…`;
    try {
      const res = await fetch("/api/tickers/load", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ticker }),
      });
      const task = await res.json();
      if (!res.ok) throw new Error(task.error || `HTTP ${res.status}`);
      for (let i = 0; i < 90; i++) {
        await new Promise((r) => setTimeout(r, 1200));
        const t = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}`).then((r) => r.json());
        if (t.status === "done") {
          if (t.result?.stage2_task_id) {
            try { sessionStorage.setItem(`glaza_stage2_${ticker}`, t.result.stage2_task_id); } catch {}
          }
          await main();
          return;
        }
        if (t.status === "error") throw new Error(t.error);
        statusLine.textContent = t.progress || `Fetching SEC XBRL & market data for ${ticker}…`;
      }
      throw new Error("Timed out waiting for Stage 1 load.");
    } catch (loadErr) {
      statusLine.textContent = "";
      errEl.innerHTML = `${esc(loadErr.message)} ${cik ? `<a href="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${cik}" target="_blank" rel="noopener" style="margin-left:8px">Inspect on SEC.gov →</a>` : ""}`;
    }
  };

  if (!apiStatus.sec_email_configured) {
    app.innerHTML = `<div class="card card-pad" style="display:grid;gap:14px;max-width:600px;margin-top:20px">
      <span class="eyebrow">On-Demand SEC Analysis</span>
      <h2>Analyze ${esc(coName)} <span class="ticker">${esc(ticker)}</span></h2>
      <p class="small muted">Enter your contact email once (required by SEC EDGAR User-Agent policy, saved strictly to git-ignored <code>config.local.yaml</code>) to download and analyze <b>${esc(ticker)}</b> on demand.</p>
      <form id="ondemand-email-form" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input type="email" id="ondemand-email" required placeholder="you@example.com"
          style="padding:7px 11px;border:1px solid var(--border-strong);border-radius:8px;background:var(--surface);min-width:240px;color:var(--text)">
        <button class="btn primary" type="submit">Save email &amp; Analyze ${esc(ticker)}</button>
      </form>
      <div class="small muted" id="ondemand-progress" aria-live="polite"></div>
      <div class="form-error" id="ondemand-error"></div>
      <div><a class="small" href="dashboard.html">← Back to Dashboard</a></div>
    </div>`;
    document.getElementById("ondemand-email-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const email = document.getElementById("ondemand-email").value.trim();
      const r = await fetch("/api/settings/sec-email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      if (r.ok) runOnDemand();
    });
    return;
  }

  app.innerHTML = `<div class="card card-pad" style="display:grid;gap:12px;max-width:600px;margin-top:20px">
    <span class="eyebrow">On-Demand SEC Loader · Stage 1 of 2</span>
    <h2>Loading ${esc(coName)} <span class="ticker">${esc(ticker)}</span></h2>
    <p class="small muted">Extracting 5-year XBRL financials, 8-quarter 10-Q trends, and live market valuation (~4 seconds). Full 10-K text, YoY Risk Diff, and AI scoring will continue in the background.</p>
    <div class="notice"><b id="ondemand-progress" aria-live="polite">Connecting to SEC EDGAR…</b></div>
    <div class="form-error" id="ondemand-error"></div>
    <div class="co-actions">
      <a class="btn sm" href="dashboard.html">← Back to Dashboard</a>
    </div>
  </div>`;
  runOnDemand();
}

async function main() {
  const app = document.getElementById("app");
  const ticker = (new URLSearchParams(location.search).get("t") || "AAPL").toUpperCase();
  let index, card, analysis, measures, apiStatus, marketData, qData, diffData, insData;
  try {
    [index, card] = await Promise.all([loadIndex(), loadCard(ticker)]);
    [analysis, measures, apiStatus, marketData, qData, diffData, insData] = await Promise.all([
      loadAnalysis(ticker),
      loadMeasures(),
      fetch("/api/status", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
      loadMarket(),
      loadQuarterly(ticker),
      loadDiff(ticker),
      loadInsiders(ticker),
    ]);
  } catch (err) {
    await handleMissingCompany(app, ticker, err);
    return;
  }
  const mq = marketData?.companies?.[ticker] || null;
  const labels = Object.fromEntries(index.metrics.map((m) => [m.id, m.label]));
  const years = card.financials;
  const latest = years.at(-1), prev = years.at(-2);
  const scoredFilings = (analysis?.filings || []).filter(
    (f) => f.ai_analysis?.measures?.some((m) => m.status === "scored")
  );
  const scoredFiling = scoredFilings[0] || latestScoredFiling(analysis);
  const priorScoredFiling = scoredFilings[1] || null;
  const comp = compositeSummary(measures, scoredFiling);
  const priorComp = priorScoredFiling ? compositeSummary(measures, priorScoredFiling) : null;
  document.title = `${displayName(card.identity.name)} (${card.identity.ticker}) · Glaza`;

  const charts = chartCards(years);
  const bannerHtml = comp.scoredItems.length
    ? compositeBanner(measures, scoredFiling)
    : unscoredCardHtml(card.identity.ticker, apiStatus);
  const aiSub = comp.scoredItems.length
    ? "Click any verified quote to open its surrounding 10-K context."
    : "Qualitative scoring runs locally or via scheduled queue — XBRL data is ready.";
  const aiCountLabel = comp.scoredItems.length ? `${comp.scoredCount}/${comp.totalCount}` : "0";
  const diffChurn = diffData?.sections?.item_1a?.counts?.churn_pct;

  let stage2Id = null;
  try { stage2Id = sessionStorage.getItem(`glaza_stage2_${ticker}`); } catch {}

  app.innerHTML = `
    ${header(card, latest, apiStatus)}
    ${kpis(latest, prev, comp, priorComp, scoredFiling?.fiscal_year ?? latest.fiscal_year, priorScoredFiling?.fiscal_year)}
    ${marketStrip(mq)}
    ${stage2Id ? `<div class="stage-banner" id="stage2-banner"><span><b>Stage 2 running:</b> <span id="stage2-progress">Downloading latest 2 10-Ks, computing YoY Risk Diff &amp; scoring…</span></span><span class="badge accent">Background</span></div>` : ""}
    <nav class="tab-bar" role="tablist" aria-label="Company sections">
      <button type="button" class="tab-btn" role="tab" data-tab="overview" aria-selected="true">Overview</button>
      <button type="button" class="tab-btn" role="tab" data-tab="ai" aria-selected="false">AI Scores <span class="tab-count">${aiCountLabel}</span></button>
      <button type="button" class="tab-btn" role="tab" data-tab="diff" aria-selected="false">Risk Diff (YoY)${diffChurn != null ? ` <span class="tab-count">${diffChurn}%</span>` : ""}</button>
      <button type="button" class="tab-btn" role="tab" data-tab="financials" aria-selected="false">Financials</button>
      <button type="button" class="tab-btn" role="tab" data-tab="insiders" aria-selected="false">Insiders (Form 4)</button>
      <button type="button" class="tab-btn" role="tab" data-tab="checks" aria-selected="false">Filings &amp; Checks</button>
    </nav>

    <section class="section" data-panel="overview" style="margin-top:20px">
      ${bannerHtml}
      <div id="overview-highlights"></div>
      <div class="section-head" style="margin-top:24px"><h2>${years.length}-year trends</h2>
        <p>Computed from XBRL facts. Hover a chart for exact values.</p></div>
      ${charts.html}
      ${renderPriceCard(mq)}
    </section>

    <section class="section" data-panel="ai" hidden style="margin-top:20px">
      <div class="section-head">
        <div><h2>AI analysis of the 10-K text</h2><p>${aiSub}</p></div>
        ${apiStatus ? `<div class="co-actions"><button type="button" class="btn sm" id="backfill-ticker-btn">Backfill all ${years.length} years</button><span class="small muted" id="backfill-status"></span></div>` : ""}
      </div>
      <div id="analysis"></div>
    </section>

    <section class="section" data-panel="diff" hidden style="margin-top:20px">
      <div class="section-head"><h2>Year-over-year 10-K diff</h2>
        <p>What changed in Item 1A Risk Factors &amp; Item 7 MD&amp;A between filings.</p></div>
      ${renderDiffPanel(diffData)}
    </section>

    <section class="section" data-panel="financials" hidden style="margin-top:20px">
      <div class="section-head">
        <div><h2>Financial statements</h2><p>Annual 10-K statements and 8-quarter 10-Q trends.</p></div>
        <div class="seg" role="group" aria-label="Statement frequency">
          <button type="button" data-fin-mode="annual" aria-pressed="true">Annual (${years.length}Y 10-K)</button>
          <button type="button" data-fin-mode="quarterly" aria-pressed="false">Quarterly (${qData?.quarters?.length || 0}Q 10-Q)</button>
        </div>
      </div>
      <div id="fin-annual">${statements(years, labels)}</div>
      <div id="fin-quarterly" hidden>${renderQuarterlyBlock(qData, labels)}</div>
    </section>

    <section class="section" data-panel="insiders" hidden style="margin-top:20px">
      <div class="section-head"><h2>Insider activity (SEC Form 4)</h2>
        <p>Trailing 12-month open-market purchases &amp; sales vs routine grants.</p></div>
      <div id="insiders-wrap">${renderInsidersBlock(insData, card.identity.ticker, apiStatus)}</div>
    </section>

    <section class="section grid grid-2" data-panel="checks" hidden style="margin-top:20px">
      <div><div class="section-head"><h2>Data checks</h2></div>${checks(card)}</div>
      <div><div class="section-head"><h2>Source filings</h2></div>${filings(card)}</div>
    </section>`;

  const TABS = new Set(["overview", "ai", "diff", "financials", "insiders", "checks"]);
  let priceDrawn = false;
  let qChartDrawn = false;
  const drawPrice = () => {
    if (priceDrawn || !mq?.history?.length) return;
    priceDrawn = true;
    const el = document.getElementById("chart-price");
    if (el) {
      lineChart(el, {
        categories: mq.history.map((h) => h.date),
        series: [{ name: ticker, color: "var(--series-1)", values: mq.history.map((h) => h.close) }],
        format: (v) => `$${v.toFixed(2)}`,
        axisFormat: (v) => `$${v.toFixed(0)}`,
        zeroBase: false,
        labelStep: Math.max(1, Math.floor(mq.history.length / 4)),
        showDots: false,
        height: 220,
        ariaLabel: `${ticker} 1-year weekly share price`,
      });
    }
  };
  const drawQuarterlyChart = () => {
    if (qChartDrawn || !qData?.quarters?.length) return;
    qChartDrawn = true;
    const el = document.getElementById("chart-quarterly");
    if (!el) return;
    const qs = [...qData.quarters].reverse();
    columnChart(el, {
      categories: qs.map((q) => q.label),
      series: [
        { name: "Revenue", color: "var(--series-1)", values: qs.map((q) => q.line_items?.revenue?.value ?? null) },
        { name: "Net income", color: "var(--series-2)", values: qs.map((q) => q.line_items?.net_income?.value ?? null) },
      ],
      format: fmtMoney,
      height: 220,
      ariaLabel: `${ticker} quarterly revenue and net income`,
    });
  };

  const activateTab = (tab, updateHash = true) => {
    const next = TABS.has(tab) ? tab : "overview";
    app.querySelectorAll("[data-tab]").forEach((b) =>
      b.setAttribute("aria-selected", String(b.dataset.tab === next)));
    app.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== next; });
    if (next === "overview") drawPrice();
    if (updateHash) history.replaceState(null, "", `#${next}`);
  };

  const initialTab = (location.hash || "#overview").replace("#", "");
  activateTab(initialTab, false);

  drawCharts(charts);
  if (initialTab === "overview") drawPrice();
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
  document.getElementById("open-ask-company")?.addEventListener("click", () => {
    openChatDrawer({
      title: `Ask ${card.identity.ticker} 10-Ks`,
      tickers: [card.identity.ticker],
      mode: "company",
      suggestions: [
        `What are the biggest risks in ${card.identity.ticker}'s latest 10-K?`,
        `How does ${card.identity.ticker} describe strategic priorities and capital allocation?`,
      ],
    });
  });

  app.querySelectorAll("[data-diff-sec]").forEach((b) => b.addEventListener("click", () => {
    const target = b.dataset.diffSec;
    app.querySelectorAll("[data-diff-sec]").forEach((x) =>
      x.setAttribute("aria-pressed", String(x.dataset.diffSec === target)));
    document.getElementById("diff-sec-1a").hidden = target !== "item_1a";
    document.getElementById("diff-sec-7").hidden = target !== "item_7";
  }));

  app.querySelectorAll("[data-fin-mode]").forEach((b) => b.addEventListener("click", () => {
    const mode = b.dataset.finMode;
    app.querySelectorAll("[data-fin-mode]").forEach((x) =>
      x.setAttribute("aria-pressed", String(x.dataset.finMode === mode)));
    document.getElementById("fin-annual").hidden = mode !== "annual";
    document.getElementById("fin-quarterly").hidden = mode !== "quarterly";
    if (mode === "quarterly") requestAnimationFrame(drawQuarterlyChart);
  }));

  document.getElementById("insiders-open-settings")?.addEventListener("click", () => openSettingsModal());
  document.getElementById("fetch-insiders-btn")?.addEventListener("click", async () => {
    const btn = document.getElementById("fetch-insiders-btn");
    const st = document.getElementById("insiders-fetch-status");
    btn.disabled = true;
    st.textContent = "Fetching Form 4 XMLs from SEC EDGAR…";
    try {
      const r = await fetch("/api/insiders/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tickers: [card.identity.ticker] }),
      });
      const task = await r.json();
      if (!r.ok) throw new Error(task.error || `HTTP ${r.status}`);
      for (let i = 0; i < 40; i++) {
        await new Promise((x) => setTimeout(x, 1500));
        const tr = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}`).then((x) => x.json());
        if (tr.status === "done") {
          const fresh = await loadInsiders(card.identity.ticker);
          document.getElementById("insiders-wrap").innerHTML = renderInsidersBlock(fresh, card.identity.ticker, apiStatus);
          return;
        }
        if (tr.status === "error") throw new Error(tr.error);
      }
    } catch (err) {
      st.textContent = err.message;
      btn.disabled = false;
    }
  });

  document.getElementById("backfill-ticker-btn")?.addEventListener("click", async () => {
    const btn = document.getElementById("backfill-ticker-btn");
    const st = document.getElementById("backfill-status");
    btn.disabled = true;
    st.textContent = "Planning historical scoring jobs…";
    try {
      const r = await fetch("/api/score/backfill", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tickers: [card.identity.ticker] }),
      });
      const task = await r.json();
      if (!r.ok) throw new Error(task.error || `HTTP ${r.status}`);
      for (let i = 0; i < 120; i++) {
        await new Promise((x) => setTimeout(x, 2000));
        const tr = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}`).then((x) => x.json());
        if (tr.status === "done") {
          const res = tr.result || {};
          st.textContent = res.mode === "api"
            ? `Scored ${res.scored_jobs} historical filing(s). Reloading…`
            : `Queued ${res.jobs_created} filing(s) in Antigravity queue.`;
          if (res.scored_jobs > 0) setTimeout(() => location.reload(), 1000);
          btn.disabled = false;
          return;
        }
        if (tr.status === "error") throw new Error(tr.error);
        st.textContent = tr.progress || "Working…";
      }
    } catch (err) {
      st.textContent = err.message;
      btn.disabled = false;
    }
  });

  document.getElementById("export-md")?.addEventListener("click", () => {
    downloadBlob(`${card.identity.ticker}_glaza_dossier.md`,
      buildMarkdownDossier(card, analysis, measures, labels), "text/markdown;charset=utf-8");
  });
  document.getElementById("export-csv")?.addEventListener("click", () => {
    downloadBlob(`${card.identity.ticker}_financials.csv`,
      buildCsvFinancials(card), "text/csv;charset=utf-8");
  });

  let removeArmed = false;
  const watchBtn = document.getElementById("watchlist-toggle");
  watchBtn?.addEventListener("click", async () => {
    if (!removeArmed) {
      removeArmed = true;
      watchBtn.textContent = `Confirm remove ${ticker}?`;
      setTimeout(() => {
        if (removeArmed) { removeArmed = false; watchBtn.textContent = "In Watchlist ✓"; }
      }, 3500);
      return;
    }
    watchBtn.disabled = true;
    watchBtn.textContent = "Removing…";
    const r = await fetch("/api/tickers/remove", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ticker }),
    });
    if (r.ok) location.href = "dashboard.html";
    else { watchBtn.disabled = false; watchBtn.textContent = "In Watchlist ✓"; }
  });

  if (stage2Id) {
    const pEl = document.getElementById("stage2-progress");
    (async () => {
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        try {
          const tr = await fetch(`/api/tasks/${encodeURIComponent(stage2Id)}`).then((r) => r.json());
          if (tr.status === "done") {
            try { sessionStorage.removeItem(`glaza_stage2_${ticker}`); } catch {}
            await main();
            return;
          }
          if (tr.status === "error") {
            try { sessionStorage.removeItem(`glaza_stage2_${ticker}`); } catch {}
            if (pEl) pEl.textContent = `Stage 2 error: ${tr.error}`;
            return;
          }
          if (pEl && tr.progress) pEl.textContent = tr.progress;
        } catch {
          return;
        }
      }
    })();
  }
}

main();
