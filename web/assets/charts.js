// Small SVG chart helpers (zero dependencies, works offline & on GitHub Pages).

import { esc, hideTip, showTip } from "./app.js";

const FONT = 12;

function niceStep(range, count) {
  const raw = range / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const n = raw / mag;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * mag;
}

export function niceTicks(min, max, count = 4) {
  if (min === max) max = min === 0 ? 1 : min * 1.1;
  const step = niceStep(max - min, count);
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const out = [];
  for (let v = lo; v <= hi + step / 2; v += step) out.push(Number(v.toFixed(10)));
  return out;
}

function mount(el, draw) {
  let lastW = 0;
  const render = () => {
    const w = Math.round(el.clientWidth);
    if (!w || w === lastW) return;
    lastW = w;
    const { svg, bind } = draw(Math.max(260, w));
    el.innerHTML = svg;
    bind?.(el.querySelector("svg"));
  };
  render();
  new ResizeObserver(() => requestAnimationFrame(render)).observe(el);
}

function colPath(x, base, end, w, r = 4) {
  const h = Math.abs(end - base);
  r = Math.min(r, h, w / 2);
  if (h === 0) return "";
  if (end < base) {
    return `M${x},${base}V${end + r}Q${x},${end} ${x + r},${end}H${x + w - r}` +
      `Q${x + w},${end} ${x + w},${end + r}V${base}Z`;
  }
  return `M${x},${base}V${end - r}Q${x},${end} ${x + r},${end}H${x + w - r}` +
    `Q${x + w},${end} ${x + w},${end - r}V${base}Z`;
}

function yAxis(ticks, y, left, right, fmt) {
  return ticks.map((t) => `<line x1="${left}" x2="${right}" y1="${y(t)}" y2="${y(t)}"
      style="stroke:${t === 0 ? "var(--axis)" : "var(--grid)"}" stroke-width="1"/>
    <text x="${left - 8}" y="${y(t) + 4}" text-anchor="end" font-size="${FONT}"
      style="fill:var(--muted)" class="num">${esc(fmt(t))}</text>`).join("");
}

function leftMargin(ticks, fmt) {
  return Math.max(...ticks.map((t) => fmt(t).length)) * 7 + 14;
}

export function legendHTML(series, kind = "box") {
  if (series.length < 2) return "";
  return `<div class="legend">${series.map((s) =>
    `<span><i class="${kind === "line" ? "line" : ""}" style="background:${s.color}"></i>
      ${esc(s.name)}</span>`).join("")}</div>`;
}

export function columnChart(el, opts) {
  const { categories, series, format, axisFormat = format, height = 260 } = opts;
  mount(el, (W) => {
    const all = series.flatMap((s) => s.values).filter((v) => v != null);
    const ticks = niceTicks(Math.min(0, ...all), Math.max(0, ...all));
    const top = 24, bottom = ticks[0] < 0 ? 46 : 30, right = 8;
    const left = leftMargin(ticks, axisFormat);
    const H = height, ih = H - top - bottom, iw = W - left - right;
    const lo = ticks[0], hi = ticks.at(-1);
    const y = (v) => top + ih - ((v - lo) / (hi - lo)) * ih;
    const band = iw / categories.length;
    const n = series.length, gap = 2;
    const bw = Math.min(24, (band * 0.55 - gap * (n - 1)) / n);
    const gw = n * bw + gap * (n - 1);
    const base = y(0);

    let marks = "", labels = "", hits = "";
    categories.forEach((cat, i) => {
      const x0 = left + band * i + (band - gw) / 2;
      series.forEach((s, j) => {
        const v = s.values[i];
        const x = x0 + j * (bw + gap);
        if (v == null) {
          labels += `<text x="${x + bw / 2}" y="${base - 6}" text-anchor="middle"
            font-size="${FONT}" style="fill:var(--muted)">—</text>`;
          return;
        }
        marks += `<path data-cat="${i}" d="${colPath(x, base, y(v), bw)}"
          style="fill:${s.color}"/>`;
        if (i === categories.length - 1 && j === 0) {
          const ty = v >= 0 ? y(v) - 7 : y(v) + 15;
          labels += `<text x="${x + bw / 2}" y="${ty}" text-anchor="middle" font-size="${FONT}"
            font-weight="560" style="fill:var(--text-2)" class="num">${esc(format(v))}</text>`;
        }
      });
      labels += `<text x="${left + band * i + band / 2}" y="${H - 10}" text-anchor="middle"
        font-size="${FONT}" style="fill:var(--text-2)">${esc(cat)}</text>`;
      hits += `<rect data-i="${i}" x="${left + band * i}" y="${top}" width="${band}"
        height="${ih}" fill="transparent"/>`;
    });

    const svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img"
        aria-label="${esc(opts.ariaLabel || "")}">
      ${yAxis(ticks, y, left, W - right, axisFormat)}${marks}${labels}${hits}</svg>`;
    return {
      svg,
      bind(svgEl) {
        svgEl.querySelectorAll("rect[data-i]").forEach((r) => {
          const i = Number(r.dataset.i);
          const move = (e) => {
            svgEl.querySelectorAll("path[data-cat]").forEach((p) => {
              p.style.opacity = Number(p.dataset.cat) === i ? 1 : 0.35;
            });
            showTip({
              title: categories[i],
              rows: series.map((s) => ({
                key: s.name, color: s.color,
                value: s.values[i] == null ? "not reported" : format(s.values[i]),
              })),
            }, e.clientX, e.clientY);
          };
          r.addEventListener("mousemove", move);
          r.addEventListener("mouseleave", () => {
            svgEl.querySelectorAll("path[data-cat]").forEach((p) => { p.style.opacity = 1; });
            hideTip();
          });
        });
      },
    };
  });
}

export function lineChart(el, opts) {
  const {
    categories, series, format, axisFormat = format, height = 260,
    zeroBase = true, labelStep = 1, showDots = true,
  } = opts;
  mount(el, (W) => {
    const all = series.flatMap((s) => s.values).filter((v) => v != null);
    const minVal = zeroBase ? Math.min(0, ...all) : Math.min(...all);
    const maxVal = zeroBase ? Math.max(...all, 0) : Math.max(...all);
    const ticks = niceTicks(minVal, maxVal);
    const top = 16, bottom = 30, right = W < 420 ? 12 : 62;
    const left = leftMargin(ticks, axisFormat);
    const H = height, ih = H - top - bottom, iw = W - left - right;
    const lo = ticks[0], hi = ticks.at(-1);
    const y = (v) => top + ih - ((v - lo) / (hi - lo)) * ih;
    const band = iw / categories.length;
    const x = (i) => left + band * i + band / 2;

    let lines = "", dots = "", labels = "";
    const ends = [];
    series.forEach((s) => {
      let d = "", pen = false;
      s.values.forEach((v, i) => {
        if (v == null) { pen = false; return; }
        d += `${pen ? "L" : "M"}${x(i)},${y(v)}`;
        pen = true;
        if (showDots) {
          dots += `<circle cx="${x(i)}" cy="${y(v)}" r="4" style="fill:${s.color};
            stroke:var(--surface)" stroke-width="2"/>`;
        }
      });
      const dash = s.dashed ? ' stroke-dasharray="5 4"' : "";
      lines += `<path d="${d}" fill="none" style="stroke:${s.color}" stroke-width="2"${dash}
        stroke-linejoin="round" stroke-linecap="round"/>`;
      const last = s.values.at(-1);
      if (last != null) ends.push({ v: last, y: y(last), s });
    });
    if (right > 40) {
      ends.sort((a, b) => a.y - b.y);
      ends.forEach((e, k) => {
        const prev = ends[k - 1], next = ends[k + 1];
        const clear = (!prev || e.y - prev.y >= 14) && (!next || next.y - e.y >= 14);
        if (clear) {
          labels += `<text x="${x(categories.length - 1) + 10}" y="${e.y + 4}"
            font-size="${FONT}" font-weight="560" style="fill:var(--text-2)"
            class="num">${esc(format(e.v))}</text>`;
        }
      });
    }
    categories.forEach((cat, i) => {
      const isLast = i === categories.length - 1;
      const tooCloseToLast = !isLast && categories.length - 1 - i < Math.max(2, Math.floor(labelStep * 0.6));
      if ((i % labelStep !== 0 || tooCloseToLast) && !isLast) return;
      labels += `<text x="${x(i)}" y="${H - 10}" text-anchor="middle" font-size="${FONT}"
        style="fill:var(--text-2)">${esc(cat)}</text>`;
    });

    const svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img"
        aria-label="${esc(opts.ariaLabel || "")}">
      ${yAxis(ticks, y, left, W - right, axisFormat)}
      <line class="xhair" x1="0" x2="0" y1="${top}" y2="${top + ih}" style="stroke:var(--axis);
        opacity:0" stroke-width="1"/>
      ${lines}${dots}${labels}
      <rect class="hit" x="${left}" y="${top}" width="${iw}" height="${ih}" fill="transparent"/>
    </svg>`;
    return {
      svg,
      bind(svgEl) {
        const hit = svgEl.querySelector(".hit");
        const xh = svgEl.querySelector(".xhair");
        hit.addEventListener("mousemove", (e) => {
          const box = svgEl.getBoundingClientRect();
          const px = ((e.clientX - box.left) / box.width) * W;
          const i = Math.max(0, Math.min(categories.length - 1, Math.floor((px - left) / band)));
          xh.setAttribute("x1", x(i));
          xh.setAttribute("x2", x(i));
          xh.style.opacity = 1;
          showTip({
            title: categories[i],
            rows: series.map((s) => ({
              key: s.name, color: s.color,
              value: s.values[i] == null ? "not reported" : format(s.values[i]),
            })),
          }, e.clientX, e.clientY);
        });
        hit.addEventListener("mouseleave", () => { xh.style.opacity = 0; hideTip(); });
      },
    };
  });
}

export function hbarChart(el, opts) {
  const { items, format, labelW = 64 } = opts;
  mount(el, (W) => {
    const vals = items.map((d) => d.value).filter((v) => v != null);
    const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals, lo === 0 ? 1e-9 : 0);
    const rowH = 30, top = 4, valueW = 82;
    const H = top * 2 + rowH * items.length;
    const x0 = labelW, x1 = W - valueW;
    const span = hi - lo || 1;
    const x = (v) => x0 + ((v - lo) / span) * (x1 - x0);
    const zero = x(0);
    let out = `<line x1="${zero}" x2="${zero}" y1="${top}" y2="${H - top}"
      style="stroke:var(--axis)" stroke-width="1"/>`;
    items.forEach((d, i) => {
      const cy = top + rowH * i + rowH / 2;
      out += `<text x="0" y="${cy + 4}" font-size="${FONT}" font-weight="600"
        style="fill:var(--text)">${esc(d.label)}</text>`;
      if (d.value == null) {
        out += `<text x="${zero + 6}" y="${cy + 4}" font-size="${FONT}"
          style="fill:var(--muted)">${esc(d.missingText || "—")}</text>`;
      } else {
        const a = x(Math.min(0, d.value)), b = x(Math.max(0, d.value));
        const w = Math.max(1, b - a), h = 16, r = Math.min(4, w / 2);
        const path = d.value >= 0
          ? `M${a},${cy - h / 2}H${b - r}Q${b},${cy - h / 2} ${b},${cy - h / 2 + r}` +
            `V${cy + h / 2 - r}Q${b},${cy + h / 2} ${b - r},${cy + h / 2}H${a}Z`
          : `M${b},${cy - h / 2}H${a + r}Q${a},${cy - h / 2} ${a},${cy - h / 2 + r}` +
            `V${cy + h / 2 - r}Q${a},${cy + h / 2} ${a + r},${cy + h / 2}H${b}Z`;
        out += `<path d="${path}" style="fill:${d.color}"/>`;
        const tx = d.value >= 0 ? b + 6 : zero + 6;
        out += `<text x="${tx}" y="${cy + 4}" font-size="${FONT}" font-weight="560"
          style="fill:var(--text-2)" class="num">${esc(format(d.value))}</text>`;
      }
      out += `<rect data-i="${i}" x="0" y="${cy - rowH / 2}" width="${W}" height="${rowH}"
        fill="transparent"/>`;
    });
    const svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img"
        aria-label="${esc(opts.ariaLabel || "")}">${out}</svg>`;
    return {
      svg,
      bind(svgEl) {
        svgEl.querySelectorAll("rect[data-i]").forEach((r) => {
          const d = items[Number(r.dataset.i)];
          r.addEventListener("mousemove", (e) => showTip({
            title: d.label,
            rows: [{
              key: opts.metricLabel || "Value", color: d.color,
              value: d.value == null ? (d.missingText || "not reported") : format(d.value),
            }],
            note: d.note,
          }, e.clientX, e.clientY));
          r.addEventListener("mouseleave", hideTip);
        });
      },
    };
  });
}

export function scatterChart(el, opts) {
  const { points, xFormat, yFormat, xLabel, yLabel, onClick, height = 340 } = opts;
  const valid = points.filter((p) => p.x != null && p.y != null);
  if (!valid.length) {
    el.innerHTML = `<div class="skeleton">No companies match both selected axes.</div>`;
    return;
  }
  mount(el, (W) => {
    const xVals = valid.map((p) => p.x);
    const yVals = valid.map((p) => p.y);
    const xTicks = niceTicks(Math.min(...xVals), Math.max(...xVals), 4);
    const yTicks = niceTicks(Math.min(...yVals), Math.max(...yVals), 4);
    const left = leftMargin(yTicks, yFormat);
    const top = 20, right = 24, bottom = 40;
    const H = height, iw = W - left - right, ih = H - top - bottom;
    const xLo = xTicks[0], xHi = xTicks.at(-1);
    const yLo = yTicks[0], yHi = yTicks.at(-1);
    const x = (v) => left + ((v - xLo) / (xHi - xLo || 1)) * iw;
    const y = (v) => top + ih - ((v - yLo) / (yHi - yLo || 1)) * ih;

    const xGrid = xTicks.map((t) => `<line x1="${x(t)}" x2="${x(t)}" y1="${top}" y2="${top + ih}"
      style="stroke:var(--grid)" stroke-width="1"/>
      <text x="${x(t)}" y="${H - 18}" text-anchor="middle" font-size="11"
        style="fill:var(--muted)" class="num">${esc(xFormat(t))}</text>`).join("");

    const dots = valid.map((p, idx) => {
      const cx = x(p.x), cy = y(p.y), r = p.r || 7;
      return `<g data-pt="${idx}" style="cursor:pointer">
        <circle cx="${cx}" cy="${cy}" r="${r}" style="fill:${p.color};fill-opacity:0.78;stroke:var(--surface);stroke-width:1.5"/>
        <text x="${cx}" y="${cy - r - 3}" text-anchor="middle" font-size="10.5" font-weight="600"
          style="fill:var(--text-2);pointer-events:none">${esc(p.ticker)}</text>
      </g>`;
    }).join("");

    const svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img"
      aria-label="${esc(opts.ariaLabel || "Scatter plot")}">
      ${yAxis(yTicks, y, left, W - right, yFormat)}${xGrid}
      <text x="${left + iw / 2}" y="${H - 3}" text-anchor="middle" font-size="11" font-weight="600"
        style="fill:var(--text-2)">${esc(xLabel || "")}</text>
      <text x="${left}" y="${top - 6}" font-size="11" font-weight="600"
        style="fill:var(--text-2)">${esc(yLabel || "")}</text>
      ${dots}</svg>`;

    return {
      svg,
      bind(svgEl) {
        svgEl.querySelectorAll("g[data-pt]").forEach((g) => {
          const p = valid[Number(g.dataset.pt)];
          g.addEventListener("mousemove", (e) => showTip({
            title: `${p.ticker} · ${p.name}`,
            rows: [
              { key: xLabel, color: p.color, value: xFormat(p.x) },
              { key: yLabel, value: yFormat(p.y) },
              ...(p.extraRows || []),
            ],
            note: p.note,
          }, e.clientX, e.clientY));
          g.addEventListener("mouseleave", hideTip);
          g.addEventListener("click", () => onClick && onClick(p));
        });
      },
    };
  });
}
