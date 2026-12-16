// V2 AI measures UI: composite score banner, measure cards, and slide-over Quote Context Drawer.

import { esc, fmtDate, getJSON } from "./app.js";

export const loadAnalysis = (ticker) =>
  getJSON(`analysis/${encodeURIComponent(ticker)}.json`).catch(() => null);
export const loadMeasures = () =>
  getJSON("analysis/measures.json").then((d) => d.measures).catch(() => []);
export const loadSummary = () => getJSON("analysis/summary.json").catch(() => ({}));

export const band = (score) => (score <= 2 ? 1 : score <= 4 ? 2 : score <= 6 ? 3 : score <= 8 ? 4 : 5);

const STATUS = {
  not_disclosed: "Not disclosed",
  needs_review: "Needs review",
  pending: "Not scored yet",
};
export const sectionName = (id) => `Item ${id.replace("item_", "").toUpperCase()}`;

export function scoreChip(status, score) {
  return status === "scored"
    ? `<span class="score10" data-band="${band(score)}"><b>${score}</b><small>/10</small></span>`
    : `<span class="badge">${STATUS[status] || STATUS.pending}</span>`;
}

function history(filings, id) {
  return `<div class="hist" aria-label="Score by fiscal year">${[...filings].reverse().map((f) => {
    const m = f.ai_analysis?.measures.find((x) => x.measure_id === id);
    const s = m?.status === "scored" ? m.score : null;
    return `<span class="hist-cell" ${s == null ? "" : `data-band="${band(s)}"`}>
      <b>${s == null ? "–" : s}</b><small>${String(f.fiscal_year).slice(2)}</small></span>`;
  }).join("")}</div>`;
}

export function latestScoredFiling(doc) {
  if (!doc?.filings?.length) return null;
  return doc.filings.find((f) => f.ai_analysis?.measures?.some((m) => m.status === "scored"))
    || doc.filings[0];
}

export function compositeSummary(measures, filing) {
  const byId = Object.fromEntries((filing?.ai_analysis?.measures || []).map((m) => [m.measure_id, m]));
  const enabled = measures.filter((d) => d.enabled || byId[d.id]);
  const scoredItems = enabled
    .map((d) => ({ def: d, res: byId[d.id] }))
    .filter((x) => x.res?.status === "scored");
  const avg = scoredItems.length
    ? scoredItems.reduce((s, x) => s + x.res.score, 0) / scoredItems.length
    : null;
  return {
    avg,
    scoredCount: scoredItems.length,
    totalCount: enabled.length,
    scoredItems,
    strong: scoredItems.filter((x) => x.res.score >= 7).length,
    mid: scoredItems.filter((x) => x.res.score >= 5 && x.res.score <= 6).length,
    risk: scoredItems.filter((x) => x.res.score <= 4).length,
  };
}

export function compositeBanner(measures, filing) {
  const sum = compositeSummary(measures, filing);
  if (!sum.scoredItems.length) return "";
  const pct = (n) => ((n / sum.scoredItems.length) * 100).toFixed(1);

  const sparks = sum.scoredItems.map((x) => {
    const h = Math.max(6, Math.round((x.res.score / 10) * 32));
    const color = x.res.score >= 7 ? "var(--accent-2)" : x.res.score >= 5 ? "var(--accent)" : "var(--warning)";
    return `<div class="spark-item" title="${esc(x.def.name)}: ${x.res.score}/10">
      <div class="spark-bar" style="height:${h}px;background:${color}"></div>
      <span>${x.res.score}</span>
    </div>`;
  }).join("");

  return `<div class="card ai-banner">
    <div class="composite-box">
      <div class="composite-ring"><div><b>${sum.avg.toFixed(1)}</b><small>/ 10</small></div></div>
      <div>
        <div class="small muted">Composite AI Score</div>
        <h3 style="margin-top:2px">${sum.scoredCount} of ${sum.totalCount} measures scored</h3>
        <div class="small muted" style="margin-top:2px">FY${filing.fiscal_year} · ${esc(filing.ai_analysis?.model || "verified")}</div>
      </div>
    </div>
    <div class="breakdown-wrap">
      <div class="breakdown-top">
        <span><b>Strong (7–10):</b> ${sum.strong}</span>
        <span><b>Moderate (5–6):</b> ${sum.mid}</span>
        <span><b>Watch / Risk (0–4):</b> ${sum.risk}</span>
      </div>
      <div class="band-bar" aria-label="Score distribution">
        ${sum.strong ? `<div class="band-seg-strong" style="width:${pct(sum.strong)}%"></div>` : ""}
        ${sum.mid ? `<div class="band-seg-mid" style="width:${pct(sum.mid)}%"></div>` : ""}
        ${sum.risk ? `<div class="band-seg-risk" style="width:${pct(sum.risk)}%"></div>` : ""}
      </div>
      <div class="spark-row">${sparks}</div>
    </div>
  </div>`;
}

export function renderOverviewHighlights(container, doc, measures, filing, { onJumpAi } = {}) {
  bindDrawerEvents();
  const sum = compositeSummary(measures, filing);
  if (!sum.scoredItems.length) {
    container.innerHTML = "";
    return;
  }
  const strengths = sum.scoredItems.slice().sort((a, b) => b.res.score - a.res.score).slice(0, 3);
  const risks = sum.scoredItems.slice().sort((a, b) => a.res.score - b.res.score).slice(0, 3);

  const rowHtml = (x) => `<button type="button" class="mini-measure" data-hl-mid="${esc(x.def.id)}">
    <div class="mini-measure-top"><b>${esc(x.def.name)}</b>${scoreChip(x.res.status, x.res.score)}</div>
    <span class="small muted">${esc(x.res.summary)}</span>
  </button>`;

  container.innerHTML = `<div class="highlights-grid">
    <section class="card card-pad" style="display:grid;gap:10px;align-content:start">
      <div class="dim-top"><h3>Top strengths</h3><button type="button" class="sort-btn small" style="color:var(--accent-text)" data-jump-ai>See all ${sum.scoredCount} →</button></div>
      ${strengths.map(rowHtml).join("")}
    </section>
    <section class="card card-pad" style="display:grid;gap:10px;align-content:start">
      <div class="dim-top"><h3>Key watchlist risks</h3><button type="button" class="sort-btn small" style="color:var(--accent-text)" data-jump-ai>See all ${sum.scoredCount} →</button></div>
      ${risks.map(rowHtml).join("")}
    </section>
  </div>`;

  const byId = Object.fromEntries(sum.scoredItems.map((x) => [x.def.id, x]));
  container.querySelectorAll("[data-jump-ai]").forEach((b) =>
    b.addEventListener("click", () => onJumpAi && onJumpAi()));
  container.querySelectorAll("[data-hl-mid]").forEach((btn) => btn.addEventListener("click", () => {
    const item = byId[btn.dataset.hlMid];
    if (item?.res?.evidence?.[0]) {
      openQuoteDrawer(doc.company.ticker, filing, item.def.name, item.res, item.res.evidence[0]);
    } else if (onJumpAi) {
      onJumpAi();
    }
  }));
}

export function bindUnscoredActions(container, ticker, apiStatus) {
  const btn = container.querySelector("[data-queue-ticker]");
  const out = container.querySelector("[data-queue-status]");
  const emailWrap = container.querySelector("[data-queue-email-wrap]");
  const emailForm = container.querySelector("[data-queue-email-form]");
  if (!btn || !out) return;

  const runQueue = async (contactEmail = null) => {
    btn.disabled = true;
    out.textContent = `Caching & queuing ${ticker} latest 10-K…`;
    try {
      const payload = contactEmail ? { ticker, contact_email: contactEmail } : { ticker };
      const res = await fetch("/api/tickers/queue", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const task = await res.json();
      if (!res.ok) throw new Error(task.error || `HTTP ${res.status}`);
      for (let i = 0; i < 90; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const tRes = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}`);
        const t = await tRes.json();
        if (t.status === "done") {
          const p = t.result.plan || {};
          out.innerHTML = `<span style="color:var(--good-text)"><b>Queued ${esc(ticker)} FY${t.result.fiscal_year}:</b> ${p.measures_queued || 0} measures added to queue (${p.already_queued || 0} already queued). Run <code>glaza score next</code> or <code>/schedule</code> in Antigravity to score at $0 API cost.</span>`;
          btn.disabled = false;
          return;
        }
        if (t.status === "error") throw new Error(t.error);
        out.textContent = t.progress || `Downloading & parsing ${ticker} 10-K… (${(i + 1) * 2}s)`;
      }
      throw new Error("Timed out waiting for background queue task.");
    } catch (err) {
      const rawMsg = String(err.message || "");
      if (rawMsg.includes("unknown action") || (apiStatus && !apiStatus.api_version)) {
        out.innerHTML = `<span class="form-error">Your local <code>glaza serve</code> process is running an older version. Press <code>Ctrl+C</code> in Terminal and run <code>.venv/bin/glaza serve</code>, then reload.</span>`;
      } else if (rawMsg.includes("contact email") && emailWrap) {
        emailWrap.hidden = false;
        out.textContent = "Enter your SEC contact email above once to download the 10-K from EDGAR.";
      } else {
        out.innerHTML = `<span class="form-error">${esc(rawMsg)}</span>`;
      }
      btn.disabled = false;
    }
  };

  btn.addEventListener("click", () => {
    if (apiStatus && !apiStatus.sec_email_configured && emailWrap) {
      // Try cached-first POST cleanly; backend only fails if HTML isn't cached yet
      runQueue();
      return;
    }
    runQueue();
  });

  emailForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    const email = emailForm.querySelector("input")?.value.trim();
    if (email) {
      if (emailWrap) emailWrap.hidden = true;
      runQueue(email);
    }
  });
}

export function unscoredCardHtml(ticker, apiStatus) {
  const isQueued = Boolean(apiStatus?.queued_tickers?.includes(ticker));
  const localBlock = apiStatus
    ? `<div class="co-actions" style="margin-top:4px">
        ${isQueued
          ? `<span class="badge accent">Queued in Antigravity ($0 API)</span>`
          : `<button type="button" class="btn primary sm" data-queue-ticker>Download &amp; queue ${esc(ticker)} for AI scoring</button>`}
        <a class="btn sm" href="measures.html">Open Measures Lab</a>
      </div>
      <div data-queue-email-wrap hidden style="margin-top:8px">
        <form data-queue-email-form style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <input type="email" required placeholder="you@example.com"
            style="padding:5px 9px;border:1px solid var(--border-strong);border-radius:7px;background:var(--surface);min-width:220px">
          <button type="submit" class="btn primary sm">Save email &amp; download</button>
        </form>
      </div>
      <div class="small muted" data-queue-status aria-live="polite">${isQueued ? `Latest 10-K is downloaded, parsed, and waiting in the scoring queue. Run <code>glaza score next</code> or <code>/schedule</code>.` : ""}</div>`
    : `<p class="small muted">Run <code>glaza download --tickers ${esc(ticker)}</code>, <code>glaza parse --tickers ${esc(ticker)}</code>, and <code>glaza score plan --tickers ${esc(ticker)}</code> locally to score this 10-K.</p>`;

  return `<div class="card card-pad" style="display:grid;gap:8px;margin-bottom:16px">
    <div class="dim-top">
      <div>
        <div class="small muted">Qualitative 10-K AI Analysis</div>
        <h3 style="margin-top:2px">${esc(ticker)} ${isQueued ? "is queued for AI scoring" : "is not scored yet"}</h3>
      </div>
      <span class="badge ${isQueued ? "accent" : ""}">${isQueued ? "Queued for AI scoring" : "Not scored yet"}</span>
    </div>
    <p class="small muted">XBRL financials and accounting consistency checks are complete. Qualitative AI scoring runs on demand via Antigravity Queue ($0 API) or Gemini API.</p>
    ${localBlock}
  </div>`;
}

function evidence(m, measureDef, filing) {
  if (!m?.evidence?.length) return "";
  return `<details class="evidence" open><summary>Verified quotes (${m.evidence.length})</summary>
    ${m.evidence.map((e, idx) => `<button type="button" class="quote-btn"
        data-measure-id="${esc(m.measure_id)}" data-measure-name="${esc(measureDef.name)}"
        data-fy="${filing.fiscal_year}" data-ev-idx="${idx}">
        <p>“${esc(e.quote)}”</p>
        <footer><span>${sectionName(e.section_id)} · chars ${e.char_start}–${e.char_end}</span>
          <span class="quote-open">View in 10-K →</span></footer>
      </button>`).join("")}</details>`;
}

function cards(doc, measures, filing) {
  const byId = Object.fromEntries((filing.ai_analysis?.measures || []).map((m) => [m.measure_id, m]));
  const prior = doc.filings.find(
    (f) => f.fiscal_year < filing.fiscal_year && f.ai_analysis?.measures?.some((m) => m.status === "scored")
  );
  const prevById = Object.fromEntries((prior?.ai_analysis?.measures || []).map((m) => [m.measure_id, m]));
  return measures.filter((d) => d.enabled || byId[d.id]).map((d) => {
    const m = byId[d.id];
    const pm = prevById[d.id];
    const dHtml = (m?.status === "scored" && pm?.status === "scored")
      ? (() => {
          const diff = m.score - pm.score;
          if (diff === 0) return "";
          return `<span class="delta-pill ${diff > 0 ? "up" : "down"}">${diff > 0 ? `+${diff}` : `−${Math.abs(diff)}`}</span>`;
        })()
      : "";
    return `<article class="card dim-card">
      <div class="dim-top"><h3>${esc(d.name)}</h3><div style="display:flex;gap:6px;align-items:center">${dHtml}${scoreChip(m?.status || "pending", m?.score)}</div></div>
      ${history(doc.filings, d.id)}
      <p>${esc(m ? m.summary : d.definition)}</p>
      ${m?.status === "scored" ? `<p class="small">Confidence: <b>${m.confidence}</b></p>` : ""}
      ${evidence(m, d, filing)}</article>`;
  }).join("");
}

function provenance(filing) {
  const a = filing.ai_analysis;
  if (!a) return "No AI analysis for this year yet.";
  const ai = a.measures.filter((m) => m.runner !== "rule");
  if (!ai.length) return "No AI analysis for this year yet. Measures marked Not disclosed were decided by rule.";
  const mode = ai[0].context_mode === "passages" ? "selected passages" : "full sections";
  return `AI-generated by ${a.model} · prompt ${a.prompt_version} · read ${mode} of the 10-K · ` +
    `${fmtDate(a.generated_at.slice(0, 10))}. Every quote verified verbatim against the filing.`;
}

function renderHighlightedParagraph(para, start, end) {
  if (start == null || end == null || start < 0 || end > para.length || start >= end) {
    return esc(para);
  }
  return `${esc(para.slice(0, start))}<mark class="quote-hl">${esc(para.slice(start, end))}</mark>${esc(para.slice(end))}`;
}

export function ensureQuoteDrawer() {
  let backdrop = document.getElementById("quote-drawer-backdrop");
  if (!backdrop) {
    backdrop = document.createElement("div");
    backdrop.className = "drawer-backdrop";
    backdrop.id = "quote-drawer-backdrop";
    backdrop.hidden = true;
    backdrop.innerHTML = `<aside class="drawer" id="quote-drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
      <div class="drawer-head">
        <div>
          <span class="eyebrow" id="drawer-eyebrow">Verified 10-K Evidence</span>
          <h2 id="drawer-title">Quote context</h2>
        </div>
        <button class="icon-btn" id="drawer-close" type="button" aria-label="Close quote drawer">✕</button>
      </div>
      <div class="drawer-body" id="drawer-body"></div>
    </aside>`;
    document.body.append(backdrop);
  }
  bindDrawerEvents();
  return backdrop;
}

export function openCitationDrawer(cite) {
  const secUrl = `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=${encodeURIComponent(cite.ticker)}&type=10-K`;
  openQuoteDrawer(
    cite.ticker,
    { fiscal_year: cite.fiscal_year, source_url: cite.source_url || secUrl },
    `${cite.ticker} · ${sectionName(cite.section_id)}`,
    { status: "citation", score: null, summary: cite.note || "Verified verbatim excerpt from filing." },
    cite,
  );
}

export function aiDeltaPill(cur, prev) {
  if (cur == null || prev == null) return "";
  const d = cur - prev;
  const cls = Math.abs(d) < 0.05 ? "flat" : d > 0 ? "up" : "down";
  const arrow = cls === "up" ? "▲" : cls === "down" ? "▼" : "●";
  const txt = `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}`;
  return `<span class="delta-pill ${cls}" title="Change vs prior scored 10-K">${arrow} ${txt} YoY</span>`;
}

export function openQuoteDrawer(ticker, filing, measureName, measureResult, ev) {
  const backdrop = ensureQuoteDrawer();
  const title = document.getElementById("drawer-title");
  const eyebrow = document.getElementById("drawer-eyebrow");
  const body = document.getElementById("drawer-body");
  if (!backdrop || !body) return;

  eyebrow.textContent = `${ticker} · FY${filing.fiscal_year} · ${sectionName(ev.section_id)}`;
  title.textContent = measureName;

  const ctx = ev.context;
  const ctxHtml = ctx
    ? `<div class="quote-context-block">
        ${ctx.before ? `<p class="ctx-neighbor">${esc(ctx.before)}</p>` : ""}
        <p class="ctx-main">${renderHighlightedParagraph(ctx.paragraph, ctx.quote_start_in_paragraph, ctx.quote_end_in_paragraph)}</p>
        ${ctx.after ? `<p class="ctx-neighbor">${esc(ctx.after)}</p>` : ""}
      </div>`
    : `<div class="quote-context-block"><p class="ctx-main"><mark class="quote-hl">${esc(ev.quote)}</mark></p>
        <p class="small muted">Paragraph context was not embedded in this export. Run <code>glaza score build</code> locally to enrich context.</p></div>`;

  body.innerHTML = `
    <div class="co-actions" style="justify-content:space-between">
      ${measureResult.score != null
        ? scoreChip(measureResult.status, measureResult.score)
        : `<span class="badge emerald">Verified verbatim quote</span>`}
      <span class="small muted num">chars ${ev.char_start}–${ev.char_end}</span>
    </div>
    <p class="small muted">${esc(measureResult.summary)}</p>
    ${ctxHtml}
    <div class="co-actions">
      <a class="btn primary sm" href="${esc(filing.source_url)}" target="_blank" rel="noopener">Open 10-K on SEC.gov</a>
      <button class="btn sm" id="expand-full-section" type="button">Expand full ${esc(sectionName(ev.section_id))}</button>
    </div>
    <div id="full-section-container"></div>`;

  backdrop.style.zIndex = "75";
  backdrop.hidden = false;

  const expandBtn = document.getElementById("expand-full-section");
  expandBtn?.addEventListener("click", async () => {
    expandBtn.disabled = true;
    const box = document.getElementById("full-section-container");
    box.innerHTML = `<div class="small muted">Loading full ${esc(sectionName(ev.section_id))} from local server…</div>`;
    try {
      const res = await fetch(`/api/section/${encodeURIComponent(ticker)}/${filing.fiscal_year}/${encodeURIComponent(ev.section_id)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const sec = await res.json();
      const hitIdx = sec.paragraphs.findIndex((p) => p.includes(ev.quote));
      box.innerHTML = `<div class="full-section-box">${sec.paragraphs.map((p, idx) => {
        if (idx === hitIdx) {
          const at = p.indexOf(ev.quote);
          return `<p id="drawer-sec-hit">${renderHighlightedParagraph(p, at, at + ev.quote.length)}</p>`;
        }
        return `<p class="muted">${esc(p)}</p>`;
      }).join("")}</div>`;
      document.getElementById("drawer-sec-hit")?.scrollIntoView({ block: "center" });
    } catch {
      box.innerHTML = `<div class="notice small"><span>Full section expansion requires running locally via <code>glaza serve</code> with cached 10-K sections.</span></div>`;
      expandBtn.disabled = false;
    }
  });
}

let drawerBound = false;
function bindDrawerEvents() {
  if (drawerBound) return;
  drawerBound = true;
  const backdrop = document.getElementById("quote-drawer-backdrop");
  const closeBtn = document.getElementById("drawer-close");
  const close = () => { if (backdrop) backdrop.hidden = true; };
  closeBtn?.addEventListener("click", close);
  backdrop?.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
}

export function renderAnalysis(el, doc, measures, { ticker = "", apiStatus = null } = {}) {
  bindDrawerEvents();
  if (!doc || !doc.filings.length || !measures.length) {
    el.innerHTML = unscoredCardHtml(ticker || doc?.company?.ticker || "", apiStatus);
    bindUnscoredActions(el, ticker || doc?.company?.ticker || "", apiStatus);
    return;
  }
  const hasAI = (f) => f.ai_analysis?.measures.some((m) => m.status === "scored");
  let current = doc.filings.find(hasAI) || doc.filings[0];
  const measureById = Object.fromEntries(measures.map((m) => [m.id, m]));

  const draw = () => {
    const byId = Object.fromEntries((current.ai_analysis?.measures || []).map((m) => [m.measure_id, m]));
    const banner = compositeBanner(measures, current);
    el.innerHTML = `<div class="toolbar"><div class="seg" role="group" aria-label="Fiscal year">
        ${[...doc.filings].reverse().map((f) => `<button type="button" data-fy="${f.fiscal_year}"
          aria-pressed="${f === current}">FY${f.fiscal_year}</button>`).join("")}</div>
      <span class="ai-label">Quote-verified AI</span></div>
      ${banner || unscoredCardHtml(doc.company.ticker, apiStatus)}
      <p class="small muted" style="margin-bottom:12px">${esc(provenance(current))}
        Scores run from 0 to 10: <b>10 = most favorable / lowest risk</b>.</p>
      ${current.amendments.length ? `<div class="notice warn" style="margin-bottom:12px">This
        10-K was later amended (${current.amendments.map((a) => `<a href="${esc(a.url)}"
        target="_blank" rel="noopener">10-K/A filed ${esc(fmtDate(a.filing_date))}</a>`).join(", ")}).
        The scores use the original filing.</div>` : ""}
      <div class="grid grid-3">${cards(doc, measures, current)}</div>`;

    if (!banner) bindUnscoredActions(el, doc.company.ticker, apiStatus);

    el.querySelectorAll("[data-fy]").forEach((b) => b.addEventListener("click", () => {
      current = doc.filings.find((f) => f.fiscal_year === Number(b.dataset.fy));
      draw();
    }));

    el.querySelectorAll(".quote-btn").forEach((btn) => btn.addEventListener("click", () => {
      const mid = btn.dataset.measureId;
      const idx = Number(btn.dataset.evIdx);
      const res = byId[mid];
      if (!res || !res.evidence?.[idx]) return;
      openQuoteDrawer(doc.company.ticker, current, measureById[mid]?.name || mid, res, res.evidence[idx]);
    }));
  };
  draw();
}
