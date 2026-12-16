// Point-in-time Backtester & Filing Event Study view.

import { esc, loadBacktest, renderShell, showError } from "./app.js";
import { hbarChart, legendHTML, lineChart } from "./charts.js";

renderShell("backtest");

const SERIES_COLORS = [
  "var(--accent)",
  "var(--series-2)",
  "#f59e0b",
  "var(--muted)",
  "var(--text-2)",
];

const STRATEGY_COLORS = {
  glaza_combined: "var(--accent)",
  custom: "var(--accent)",
  ai_top: "var(--series-2)",
  ai_bottom: "#e11d48",
  quality_compounders: "var(--accent)",
  high_growth: "#8b5cf6",
  fcf_value: "var(--series-2)",
  equal_weight: "#f59e0b",
  spy: "var(--text-2)",
};

const pct = (v, digits = 1) =>
  v == null ? "—" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(digits)}%`;
const signedClass = (v) => (v == null ? "" : v >= 0 ? "bt-pos" : "bt-neg");
const money = (v) =>
  v == null ? "—" : "$" + Math.round(v).toLocaleString("en-US");
const shortMoney = (v) =>
  v >= 1000 ? `$${(v / 1000).toFixed(v >= 20000 ? 0 : 1)}k` : `$${Math.round(v)}`;

const state = {
  data: null,
  suiteKey: "suite_2y_ai",
  customSuite: null,
  icHorizon: "90d",
  localApi: false,
};

async function detectLocalApi() {
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    state.localApi = r.ok;
  } catch {
    state.localApi = false;
  }
  const runBtn = document.getElementById("bt-sim-run");
  const sub = document.getElementById("bt-sim-sub");
  if (!state.localApi) {
    runBtn.disabled = true;
    runBtn.title = "Start local server (`glaza serve`) to run live custom simulations";
    sub.textContent = "Showing precomputed snapshot (static mode). Start `glaza serve` locally to tune weights interactively.";
  }
}

function activeSuite() {
  if (state.customSuite) return state.customSuite;
  return state.data[state.suiteKey];
}

function renderKPIs(suite) {
  const strategies = suite.strategies || [];
  const primary = strategies[0];
  const spy = strategies.find((s) => s.id === "spy");
  const ew = strategies.find((s) => s.id === "equal_weight");
  const m = primary?.metrics || {};

  let fourthLabel = "Universe Equal Weight";
  let fourthVal = ew ? pct(ew.metrics.cagr) : "—";
  let fourthNote = ew ? `Sharpe ${ew.metrics.sharpe ?? "—"} · ${suite.meta.n_tickers} tickers` : "";
  if (suite.meta.top_minus_bottom_cagr != null) {
    fourthLabel = "AI Top − Bottom Spread";
    fourthVal = `${pct(suite.meta.top_minus_bottom_cagr)} CAGR`;
    fourthNote = "Long top tercile vs bottom AI portfolio";
  }

  document.getElementById("bt-kpis").innerHTML = `
    <div class="card card-pad stat">
      <span class="label">${esc(primary?.label || "Primary Strategy")}</span>
      <span class="value num ${signedClass(m.cagr)}">${pct(m.cagr)} CAGR</span>
      <span class="note">Total ${pct(m.total_return)} · Ends ${money(primary?.ending_value)}</span>
    </div>
    <div class="card card-pad stat">
      <span class="label">Risk-Adjusted Sharpe</span>
      <span class="value num">${m.sharpe ?? "—"}</span>
      <span class="note">Max DD ${pct(m.max_drawdown)} · Vol ${(m.annualized_vol * 100).toFixed(1)}%</span>
    </div>
    <div class="card card-pad stat">
      <span class="label">Alpha vs SPY</span>
      <span class="value num ${signedClass(m.alpha_vs_spy)}">${pct(m.alpha_vs_spy)}</span>
      <span class="note">SPY CAGR ${spy ? pct(spy.metrics.cagr) : "—"} (Sharpe ${spy?.metrics.sharpe ?? "—"})</span>
    </div>
    <div class="card card-pad stat">
      <span class="label">${esc(fourthLabel)}</span>
      <span class="value num ${suite.meta.top_minus_bottom_cagr != null ? signedClass(suite.meta.top_minus_bottom_cagr) : ""}">${fourthVal}</span>
      <span class="note">${esc(fourthNote)}</span>
    </div>
  `;
}

function renderEquityCurve(suite) {
  const meta = suite.meta;
  document.getElementById("bt-meta-line").textContent =
    `${meta.start_date} to ${meta.end_date} · ${meta.trading_days} trading days · ${meta.n_tickers} tickers · ${meta.n_filings} filings · ${meta.rebalance} rebalance (${meta.cost_bps} bps slippage)`;
  document.getElementById("bt-curve-title").textContent = `${suite.title} — Growth of $10,000`;
  document.getElementById("bt-curve-sub").textContent = suite.subtitle;

  const series = (suite.strategies || []).map((st, idx) => ({
    name: st.label,
    color: STRATEGY_COLORS[st.id] || SERIES_COLORS[idx % SERIES_COLORS.length],
    values: st.curve,
    dashed: st.id === "spy",
  }));

  document.getElementById("bt-curve-legend").innerHTML = legendHTML(series, "line");
  lineChart(document.getElementById("bt-curve-chart"), {
    categories: suite.dates,
    series,
    format: money,
    axisFormat: shortMoney,
    height: 300,
    zeroBase: false,
    showDots: false,
    labelStep: Math.max(1, Math.floor(suite.dates.length / 7)),
    ariaLabel: `${suite.title} growth of $10,000 chart`,
  });
}

function renderMetricsTable(suite) {
  const tbody = document.querySelector("#bt-metrics-table tbody");
  tbody.innerHTML = (suite.strategies || []).map((st, idx) => {
    const m = st.metrics;
    const isSpy = st.id === "spy";
    const color = STRATEGY_COLORS[st.id] || SERIES_COLORS[idx % SERIES_COLORS.length];
    const alphaCell = isSpy ? "—" : pct(m.alpha_vs_spy);
    const winCell = isSpy || m.monthly_win_rate == null ? "—" : `${(m.monthly_win_rate * 100).toFixed(0)}%`;
    return `<tr>
      <td><span class="swatch" style="background:${color};display:inline-block;margin-right:7px"></span><strong>${esc(st.label)}</strong></td>
      <td class="num ${signedClass(m.total_return)}">${pct(m.total_return)}</td>
      <td class="num ${signedClass(m.cagr)}">${pct(m.cagr)}</td>
      <td class="num">${(m.annualized_vol * 100).toFixed(1)}%</td>
      <td class="num">${m.sharpe ?? "—"}</td>
      <td class="num bt-extra-col">${m.sortino ?? "—"}</td>
      <td class="num bt-neg">${pct(m.max_drawdown)}</td>
      <td class="num ${isSpy ? "" : signedClass(m.alpha_vs_spy)}">${alphaCell}</td>
      <td class="num bt-extra-col">${winCell}</td>
      <td class="num bt-extra-col">${(m.annual_turnover * 100).toFixed(0)}%</td>
      <td class="num"><strong>${money(st.ending_value)}</strong></td>
    </tr>`;
  }).join("");

  const activeHoldingsStrats = (suite.strategies || []).filter(
    (s) => s.id !== "spy" && s.id !== "equal_weight" && (s.current_holdings || []).length > 0
  );
  document.getElementById("bt-holdings").innerHTML = activeHoldingsStrats.map((st) => {
    const pills = st.current_holdings.map((h) =>
      `<a class="bt-pill" href="company.html?t=${encodeURIComponent(h.ticker)}">
        <b>${esc(h.ticker)}</b>
        ${h.ai_composite != null ? `<span class="num">AI ${h.ai_composite}</span>` : ""}
        ${h.score != null ? `<span class="num">${h.score > 0 && h.ai_composite == null ? "+" : ""}${h.score}</span>` : ""}
      </a>`
    ).join("");
    return `<div class="card card-pad" style="padding:12px">
      <div class="small" style="font-weight:600">${esc(st.label)} (${st.current_holdings.length})</div>
      <div class="bt-holding-pills">${pills}</div>
    </div>`;
  }).join("");
}

function renderEventStudy() {
  const es = state.data.event_study;
  document.getElementById("bt-event-sub").textContent =
    `${es.n_events} scored 10-K filings analyzed at 30D / 90D / 180D post-filing horizons.`;

  const tbody = document.querySelector("#bt-tercile-table tbody");
  tbody.innerHTML = (es.terciles || []).map((row) => {
    const h30 = row.horizons["30d"] || {};
    const h90 = row.horizons["90d"] || {};
    const h180 = row.horizons["180d"] || {};
    const beat = h90.spy_beat_rate != null ? `${(h90.spy_beat_rate * 100).toFixed(0)}%` : "—";
    return `<tr>
      <td><strong>${esc(row.bucket)} Tercile</strong></td>
      <td class="num">${row.count}</td>
      <td class="num">${row.avg_ai_score != null ? row.avg_ai_score.toFixed(2) : "—"}</td>
      <td class="num ${signedClass(h30.mean_excess)}">${pct(h30.mean_excess)}</td>
      <td class="num ${signedClass(h90.mean_excess)}">${pct(h90.mean_excess)}</td>
      <td class="num ${signedClass(h180.mean_excess)}">${pct(h180.mean_excess)}</td>
      <td class="num">${beat}</td>
    </tr>`;
  }).join("");

  const cic = es.composite_ic || {};
  const fmtIc = (h) => (cic[h]?.ic != null ? `${cic[h].ic >= 0 ? "+" : ""}${cic[h].ic.toFixed(3)} (n=${cic[h].n})` : "—");
  document.getElementById("bt-composite-ic-row").innerHTML =
    `<strong>AI Composite Spearman Rank IC:</strong> 30D = <code>${fmtIc("30d")}</code> · 90D = <code>${fmtIc("90d")}</code> · 180D = <code>${fmtIc("180d")}</code>`;

  renderMeasureICChart();
  renderEventLogTable(es.events || []);
}

function renderMeasureICChart() {
  const es = state.data.event_study;
  const hk = `ic_${state.icHorizon}`;
  const nk = `n_${state.icHorizon}`;
  const sorted = [...(es.measure_ics || [])].sort(
    (a, b) => (b[hk] ?? -99) - (a[hk] ?? -99)
  );

  const items = sorted.map((m) => {
    const v = m[hk];
    return {
      label: m.name.length > 29 ? `${m.name.slice(0, 28)}…` : m.name,
      value: v,
      color: v == null ? "var(--muted)" : v >= 0 ? "var(--series-2)" : "#e11d48",
      tip: {
        title: m.name,
        rows: [
          { key: `${state.icHorizon.toUpperCase()} Spearman IC`, value: v != null ? `${v >= 0 ? "+" : ""}${v.toFixed(3)}` : "—" },
          { key: "30D IC", value: m.ic_30d != null ? `${m.ic_30d >= 0 ? "+" : ""}${m.ic_30d.toFixed(3)}` : "—" },
          { key: "90D IC", value: m.ic_90d != null ? `${m.ic_90d >= 0 ? "+" : ""}${m.ic_90d.toFixed(3)}` : "—" },
          { key: "180D IC", value: m.ic_180d != null ? `${m.ic_180d >= 0 ? "+" : ""}${m.ic_180d.toFixed(3)}` : "—" },
          { key: "Filings (n)", value: String(m[nk] ?? 0) },
        ],
      },
    };
  });

  hbarChart(document.getElementById("bt-ic-chart"), {
    items,
    labelW: 205,
    format: (v) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(3)}`),
    ariaLabel: "Spearman rank information coefficient by qualitative measure",
  });
}

function renderEventLogTable(events) {
  document.getElementById("bt-events-count").textContent = String(events.length);
  const tbody = document.querySelector("#bt-events-table tbody");
  tbody.innerHTML = events.map((ev) => {
    const e30 = ev.horizons["30d"]?.excess;
    const e90 = ev.horizons["90d"]?.excess;
    const e180 = ev.horizons["180d"]?.excess;
    return `<tr>
      <td><a href="company.html?t=${encodeURIComponent(ev.ticker)}"><b>${esc(ev.ticker)}</b></a></td>
      <td class="num">${ev.fiscal_year}</td>
      <td>${esc(ev.filing_date)}</td>
      <td>${esc(ev.entry_date)}</td>
      <td class="num">${ev.ai_composite.toFixed(2)}</td>
      <td><span class="badge">${esc(ev.tercile)}</span></td>
      <td class="num ${signedClass(e30)}">${pct(e30)}</td>
      <td class="num ${signedClass(e90)}">${pct(e90)}</td>
      <td class="num ${signedClass(e180)}">${pct(e180)}</td>
    </tr>`;
  }).join("");
}

function renderActiveSuite() {
  const suite = activeSuite();
  if (!suite) return;
  renderKPIs(suite);
  renderEquityCurve(suite);
  renderMetricsTable(suite);
}

function syncSimulatorForSuite() {
  const is5y = state.suiteKey === "suite_5y";
  const aiInput = document.getElementById("w-ai");
  const qInput = document.getElementById("w-quality");
  const gInput = document.getElementById("w-growth");
  const vInput = document.getElementById("w-value");
  aiInput.disabled = is5y;
  if (is5y) {
    aiInput.value = "0";
    qInput.value = "50";
    gInput.value = "0";
    vInput.value = "50";
    document.getElementById("val-ai").textContent = "0% (2Y only)";
  } else {
    aiInput.value = "50";
    qInput.value = "30";
    gInput.value = "0";
    vInput.value = "20";
    document.getElementById("val-ai").textContent = "50%";
  }
  document.getElementById("val-quality").textContent = `${qInput.value}%`;
  document.getElementById("val-growth").textContent = `${gInput.value}%`;
  document.getElementById("val-value").textContent = `${vInput.value}%`;
}

function bindEvents() {
  ["suite_2y_ai", "suite_5y"].forEach((key) => {
    const btn = document.querySelector(`button[data-suite="${key}"]`);
    btn.addEventListener("click", () => {
      state.suiteKey = key;
      state.customSuite = null;
      document.getElementById("bt-sim-reset").hidden = true;
      document.querySelectorAll("button[data-suite]").forEach((b) =>
        b.setAttribute("aria-selected", String(b.dataset.suite === key))
      );
      syncSimulatorForSuite();
      renderActiveSuite();
    });
  });

  document.querySelectorAll(".ic-h-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.icHorizon = btn.dataset.h;
      document.querySelectorAll(".ic-h-btn").forEach((b) =>
        b.setAttribute("aria-selected", String(b.dataset.h === state.icHorizon))
      );
      renderMeasureICChart();
    });
  });

  [
    ["w-ai", "val-ai"],
    ["w-quality", "val-quality"],
    ["w-growth", "val-growth"],
    ["w-value", "val-value"],
  ].forEach(([id, out]) => {
    const inp = document.getElementById(id);
    inp.addEventListener("input", () => {
      document.getElementById(out).textContent = `${inp.value}%`;
    });
  });

  document.getElementById("bt-sim-run").addEventListener("click", async () => {
    if (!state.localApi) return;
    const btn = document.getElementById("bt-sim-run");
    const prev = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Running…";
    try {
      const payload = {
        suite: state.suiteKey === "suite_5y" ? "5y" : "2y",
        top_n: Number(document.getElementById("sim-top-n").value || 8),
        rebalance: document.getElementById("sim-rebal").value || "quarterly",
        cost_bps: Number(document.getElementById("sim-cost").value || 10),
        weights: {
          ai: Number(document.getElementById("w-ai").value || 0) / 100,
          quality: Number(document.getElementById("w-quality").value || 0) / 100,
          growth: Number(document.getElementById("w-growth").value || 0) / 100,
          value: Number(document.getElementById("w-value").value || 0) / 100,
        },
      };
      const res = await fetch("/api/backtest/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.customSuite = await res.json();
      document.getElementById("bt-sim-reset").hidden = false;
      renderActiveSuite();
    } catch (err) {
      showError(document.getElementById("bt-kpis"), err);
    } finally {
      btn.disabled = !state.localApi;
      btn.textContent = prev;
    }
  });

  const simToggle = document.getElementById("bt-sim-toggle");
  const simDrawer = document.getElementById("bt-sim-drawer");
  simToggle?.addEventListener("click", () => {
    const open = simDrawer.hidden;
    simDrawer.hidden = !open;
    simToggle.setAttribute("aria-expanded", String(open));
    simToggle.textContent = open ? "Customize strategy ▴" : "Customize strategy ▾";
  });

  const colsToggle = document.getElementById("bt-cols-toggle");
  const metricsTbl = document.getElementById("bt-metrics-table");
  colsToggle?.addEventListener("click", () => {
    const show = metricsTbl.classList.toggle("show-all-cols");
    colsToggle.setAttribute("aria-expanded", String(show));
    colsToggle.textContent = show ? "Fewer metrics" : "More metrics";
  });

  document.getElementById("bt-sim-reset").addEventListener("click", () => {
    state.customSuite = null;
    document.getElementById("bt-sim-reset").hidden = true;
    renderActiveSuite();
  });
}

(async function init() {
  const root = document.getElementById("backtest-root");
  try {
    await detectLocalApi();
    const data = await loadBacktest();
    if (!data) {
      throw new Error("web/data/backtest.json not found — run `glaza backtest` to generate it.");
    }
    state.data = data;
    bindEvents();
    syncSimulatorForSuite();
    renderActiveSuite();
    renderEventStudy();
  } catch (err) {
    showError(root, err);
  }
})();
