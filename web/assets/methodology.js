// Methodology page: data-quality figures computed live from every company card.

import { esc, loadCard, loadIndex, renderShell, showError } from "./app.js";

renderShell("methodology");

const COVERAGE = ["revenue", "gross_profit", "operating_income", "net_income", "eps_diluted",
  "total_assets", "total_liabilities", "equity", "total_debt", "operating_cash_flow", "capex"];

async function main() {
  let index, cards;
  try {
    index = await loadIndex();
    cards = await Promise.all(index.companies.map((c) => loadCard(c.ticker)));
  } catch (err) {
    showError(document.getElementById("coverage"), err);
    return;
  }
  const labels = Object.fromEntries(index.metrics.map((m) => [m.id, m.label]));
  const checks = cards.flatMap((c) => c.checks);
  const count = (s) => checks.filter((c) => c.status === s).length;
  const years = cards.reduce((a, c) => a + c.financials.length, 0);

  document.getElementById("dq-stats").innerHTML = [
    ["Checks passed", `${count("pass")} of ${count("pass") + count("fail")}`,
      `${count("not_testable")} not testable`],
    ["Company-years", years, `${cards.length} companies, ${(years / cards.length).toFixed(1)} avg fiscal years`],
  ].map(([l, v, s]) => `<div class="card stat"><span class="stat-label">${l}</span>
    <span class="stat-value">${v}</span><span class="stat-sub">${s}</span></div>`).join("");

  const rows = COVERAGE.map((id) => {
    let reported = 0, derived = 0, nm = 0, missing = 0;
    const gaps = new Set();
    for (const card of cards) {
      for (const fy of card.financials) {
        const m = fy.line_items[id];
        if (m.status === "reported") reported++;
        else if (m.status === "derived") derived++;
        else if (m.status === "not_meaningful") nm++;
        else { missing++; gaps.add(card.identity.ticker); }
      }
    }
    return { id, reported, derived, nm, missing, gaps: [...gaps] };
  });
  document.getElementById("coverage").innerHTML = `<table class="data">
    <thead><tr><th>Line item</th><th class="r">Reported</th><th class="r">Derived</th>
      <th class="r">n/m</th><th class="r">Missing</th><th>Missing for</th></tr></thead>
    <tbody>${rows.map((r) => `<tr><td>${esc(labels[r.id])}</td>
      <td class="r">${r.reported}</td><td class="r">${r.derived}</td><td class="r">${r.nm}</td>
      <td class="r">${r.missing}</td><td class="muted small">${esc(r.gaps.join(", ") || "—")}</td>
    </tr>`).join("")}</tbody></table>`;
  document.getElementById("dq-note").textContent =
    `Computed from all ${cards.length} company cards, out of ${years} company-years.`;
}

main();
