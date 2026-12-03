// Measures page: list, enable/disable, async EDGAR update check, and bounded-poll Measure Lab.

import { esc, renderShell } from "./app.js";
import { loadAnalysis, loadMeasures, scoreChip, sectionName } from "./analysis.js";

renderShell("measures");
const $ = (id) => document.getElementById(id);
const MAX_POLL_ATTEMPTS = 60;
let api = null;
let pollTimer = null;

async function call(path, body) {
  const res = await fetch(`/api/${path}`, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

const RUNNERS = {
  antigravity_scheduled: "Antigravity Queue ($0 API)",
  gemini_api: "Gemini API",
  openai_compatible: "OpenAI-compatible",
};

function statusTiles() {
  const c = api.coverage;
  const totalCos = api.companies_total ?? api.tickers?.length ?? 0;
  const scoredCos = api.companies_scored ?? 0;
  const tiles = [
    ["Scored companies", `${scoredCos} of ${totalCos}`, `${c.scored || 0} measures scored`],
    ["Not disclosed", c.not_disclosed || 0, "decided by rule or by AI"],
    ["Needs review", c.needs_review || 0, "failed evidence check twice"],
    ["Waiting queue", api.jobs_waiting, `${c.pending || 0} pending · ${RUNNERS[api.runner] || api.runner}`],
  ];
  $("status").innerHTML = tiles.map(([l, v, s]) => `<div class="card stat">
    <span class="stat-label">${l}</span><span class="stat-value">${v}</span>
    <span class="stat-sub">${esc(s)}</span></div>`).join("");
}

async function renderList() {
  const measures = api ? (await call("measures")).measures : await loadMeasures();
  $("list").innerHTML = `<table class="data wrap"><thead><tr><th>Measure</th><th>Sections</th>
    <th>Definition</th><th>Status</th></tr></thead><tbody>${measures.map((m) => `<tr>
      <td><b>${esc(m.name)}</b><br><span class="small muted num">${esc(m.id)}</span></td>
      <td class="small muted">${m.sections_to_read.map(sectionName).join(", ")}</td>
      <td class="small">${esc(m.definition)}</td>
      <td>${api ? `<button type="button" class="chip" data-id="${esc(m.id)}" aria-pressed="${m.enabled}">
        ${m.enabled ? "Enabled" : "Disabled"}</button>` : `<span class="badge">${m.enabled ? "Enabled" : "Disabled"}</span>`}</td>
    </tr>`).join("")}</tbody></table>`;
  $("list").querySelectorAll("[data-id]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    await call("measures/enabled", { id: b.dataset.id, enabled: b.getAttribute("aria-pressed") !== "true" });
    await renderList();
  }));
}

function formData() {
  const f = new FormData($("form"));
  const get = (k) => (f.get(k) || "").toString().trim();
  return {
    name: get("name"), id: get("id"), definition: get("definition"),
    direction_10: get("direction_10"), direction_0: get("direction_0"),
    sections_to_read: [...$("sections").querySelectorAll('[aria-pressed="true"]')].map((b) => b.dataset.s),
    keywords: get("keywords").split(",").map((s) => s.trim()).filter(Boolean),
    rubric: { "0-2": get("r0"), "3-4": get("r1"), "5-6": get("r2"), "7-8": get("r3"), "9-10": get("r4") },
  };
}

function showResult(r, id) {
  $("cancel-poll").hidden = true;
  const m = r.result;
  $("test-result").innerHTML = `<div class="notice" style="display:block">
    <div class="dim-top"><b>Test result: ${esc(r.ticker)} FY${r.year}</b>${scoreChip(m.status, m.score)}</div>
    <p style="margin:8px 0">${esc(m.summary)} <span class="muted">Confidence: ${m.confidence}.</span></p>
    ${m.evidence.map((e) => `<blockquote><p>${esc(e.quote)}</p><footer>${sectionName(e.section_id)}</footer></blockquote>`).join("")}
    ${m.status === "needs_review" ? "" : `<button class="btn primary" id="activate" type="button">Activate and queue every filing</button>`}
    </div>`;
  $("activate")?.addEventListener("click", async () => {
    $("activate").disabled = true;
    try {
      const out = await call("measures/activate", { id });
      $("test-result").innerHTML = `<div class="notice"><span><strong>Activated.</strong>
        ${out.measures_queued} filings queued, ${out.not_disclosed_by_rule} not disclosed by rule.</span></div>`;
      api = await call("status");
      statusTiles();
      await renderList();
    } catch (err) {
      $("draft-error").textContent = err.message;
      $("activate").disabled = false;
    }
  });
}

function stopPolling(msg = "") {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
  $("cancel-poll").hidden = true;
  if (msg) $("draft-error").textContent = msg;
}

async function poll(id, attempt = 0) {
  if (attempt >= MAX_POLL_ATTEMPTS) {
    stopPolling("Stopped waiting after 5 minutes. Once your scoring task finishes the job, click Run the test or reload.");
    return;
  }
  const r = await call(`measures/test/${id}`);
  if (r.status === "done" && r.result) {
    showResult(r, id);
    return;
  }
  $("cancel-poll").hidden = false;
  pollTimer = setTimeout(() => {
    poll(id, attempt + 1).catch((e) => stopPolling(e.message));
  }, 5000);
}

function setupForm() {
  $("new-section").hidden = false;
  $("sections").innerHTML = api.sections.map((s) => `<button type="button" class="chip" data-s="${s}"
    aria-pressed="false">${sectionName(s)}</button>`).join("");
  $("sections").querySelectorAll("button").forEach((b) => b.addEventListener("click", () =>
    b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"))));
  const name = $("form").elements.name, id = $("form").elements.id;
  let typed = false;
  id.addEventListener("input", () => { typed = id.value !== ""; });
  name.addEventListener("input", () => {
    if (!typed) id.value = name.value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
  });
  const ticker = $("test-ticker");
  ticker.innerHTML = api.tickers.map((t) => `<option>${esc(t)}</option>`).join("");
  const years = async () => {
    const doc = await loadAnalysis(ticker.value);
    $("test-year").innerHTML = (doc?.filings || []).map((f) => `<option>${f.fiscal_year}</option>`).join("");
  };
  ticker.addEventListener("change", years);
  years();

  $("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("form-error").textContent = "";
    try {
      const d = await call("measures/draft", { form: formData() });
      $("draft").hidden = false;
      $("prompt").value = d.prompt;
      $("schema").textContent = JSON.stringify(d.schema_entry, null, 2);
      $("test-result").innerHTML = "";
      $("draft").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) { $("form-error").textContent = err.message; }
  });
  $("cancel-poll").addEventListener("click", () => stopPolling("Polling cancelled. Job remains in queue."));
  $("run-test").addEventListener("click", async () => {
    stopPolling();
    $("draft-error").textContent = "";
    try {
      const t = await call("measures/test", {
        form: formData(), prompt: $("prompt").value,
        ticker: ticker.value, year: $("test-year").value,
      });
      $("test-result").innerHTML = `<div class="notice"><span><strong>Test queued.</strong>
        Waiting for job <code>${esc(t.job_id)}</code> (checked every 5s, up to 5 min).</span></div>`;
      poll(t.id, 0);
    } catch (err) { $("draft-error").textContent = err.message; }
  });
}

function setupUpdates() {
  $("update-section").hidden = false;
  $("check-updates").addEventListener("click", async () => {
    const b = $("check-updates"), out = $("update-result");
    b.disabled = true;
    out.textContent = "Starting background EDGAR update check…";
    try {
      const task = await call("updates", {});
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const t = await call(`tasks/${encodeURIComponent(task.task_id)}`);
        if (t.status === "done") {
          const r = t.result;
          const lines = [...r.found, ...r.downloaded.map((x) => `Downloaded ${x}`),
            ...r.amended.map((x) => `Amended ${x}`), ...r.attention, ...r.failed.map((x) => `Failed: ${x}`)];
          out.innerHTML = `${r.skipped.length} up to date, ${r.found.length} new, ${r.failed.length} failed.` +
            (lines.length ? `<ul>${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : "");
          b.disabled = false;
          return;
        }
        if (t.status === "error") throw new Error(t.error);
        out.textContent = `Checking SEC EDGAR… (${(i + 1) * 2}s)`;
      }
      throw new Error("Update check timed out.");
    } catch (err) { out.textContent = err.message; }
    b.disabled = false;
  });
}

async function main() {
  try { api = await call("status"); } catch { api = null; }
  if (api) {
    statusTiles();
    setupForm();
    setupUpdates();
  } else {
    $("api-note").innerHTML = `<div class="notice" style="margin-bottom:20px"><span>Read-only view.
      Start <code>glaza serve</code> locally to toggle measures, launch the Measure Lab, or poll EDGAR.</span></div>`;
  }
  await renderList();
}

main();
