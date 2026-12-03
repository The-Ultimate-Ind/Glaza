"""Analyst dossier export (Markdown / CSV) and read-only DuckDB query runner."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Literal

import duckdb

from .config import ROOT
from .jobs import Paths, read_json
from .measures import load_measures


def _fmt_money(v: float | None) -> str:
    if v is None:
        return "—"
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e12:
        return f"{sign}${a / 1e12:.2f}T"
    if a >= 1e9:
        return f"{sign}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    return f"{sign}${a:,.0f}"


def _fmt_metric(m: dict[str, Any] | None, metric_id: str) -> str:
    if not m:
        return "—"
    if m.get("status") == "not_meaningful":
        return "n/m"
    v = m.get("value")
    if v is None:
        return "—"
    unit = m.get("unit")
    if unit == "USD":
        return _fmt_money(v)
    if unit == "USD/shares":
        return f"-${abs(v):.2f}" if v < 0 else f"${v:.2f}"
    if unit == "shares":
        return f"{v / 1e9:.2f}B" if abs(v) >= 1e9 else f"{v:,.0f}"
    if metric_id in ("current_ratio", "debt_to_equity"):
        return f"{v:.2f}x"
    pct = f"{abs(v) * 100:.1f}%"
    if v < 0:
        return f"-{pct}"
    return f"+{pct}" if metric_id.endswith("_yoy") and v > 0 else pct


def export_markdown_report(
    ticker: str,
    paths: Paths | None = None,
    output_dir: Path | None = None,
) -> str:
    """Build a clean Markdown analyst dossier for ``ticker``."""
    ticker = ticker.strip().upper()
    paths = paths or Paths()
    output_dir = output_dir or (ROOT / "output")
    card_path = paths.cards / f"{ticker}.json"
    if not card_path.exists():
        raise FileNotFoundError(f"No exported company card found for {ticker} at {card_path}")
    card = read_json(card_path)
    ident = card["identity"]
    analysis_path = output_dir / f"{ticker}.json"
    if not analysis_path.exists():
        alt = paths.cards.parent / "analysis" / f"{ticker}.json"
        analysis_path = alt if alt.exists() else analysis_path
    analysis = read_json(analysis_path) if analysis_path.exists() else None
    measures_meta = {m.id: m.name for m in load_measures(include_disabled=True)}

    lines = [
        f"# {ident['name']} ({ident['ticker']}) — Glaza 10-K Dossier",
        "",
        f"- **Sector:** {ident.get('sector') or '—'}",
        f"- **SIC:** {ident.get('sic') or '—'} ({ident.get('sic_description') or '—'})",
        f"- **CIK:** `{ident['cik']:010d}` (Filings CIK `{ident['filings_cik']:010d}`)",
        f"- **Statement Type:** {ident['statement_type']}",
        f"- **Fiscal Year End:** {ident.get('fiscal_year_end') or '—'}",
        "",
        "## 5-Year Financial Summary",
        "",
    ]

    fins = card.get("financials", [])
    if fins:
        fys = [f"FY{y['fiscal_year']}" for y in fins]
        lines.append("| Metric | " + " | ".join(fys) + " |")
        lines.append("| --- | " + " | ".join("---:" for _ in fys) + " |")
        rows = [
            ("revenue", "Revenue", "line_items"),
            ("gross_profit", "Gross Profit", "line_items"),
            ("operating_income", "Operating Income", "line_items"),
            ("net_income", "Net Income", "line_items"),
            ("eps_diluted", "EPS (Diluted)", "line_items"),
            ("total_assets", "Total Assets", "line_items"),
            ("total_debt", "Total Debt", "line_items"),
            ("cash", "Cash & Equivalents", "line_items"),
            ("free_cash_flow", "Free Cash Flow", "ratios"),
            ("gross_margin", "Gross Margin", "ratios"),
            ("operating_margin", "Operating Margin", "ratios"),
            ("net_margin", "Net Margin", "ratios"),
            ("roe", "ROE", "ratios"),
            ("revenue_yoy", "Revenue YoY", "ratios"),
        ]
        for key, label, bucket in rows:
            vals = [_fmt_metric(y[bucket].get(key), key) for y in fins]
            lines.append(f"| {label} | " + " | ".join(vals) + " |")
    lines.append("")

    # AI analysis section
    lines.append("## Qualitative 10-K AI Analysis")
    lines.append("")
    scored_filing = None
    if analysis:
        for f in analysis.get("filings", []):
            if f.get("ai_analysis") and any(
                m["status"] == "scored" for m in f["ai_analysis"]["measures"]
            ):
                scored_filing = f
                break
        if not scored_filing and analysis.get("filings"):
            scored_filing = analysis["filings"][0]

    if scored_filing and scored_filing.get("ai_analysis"):
        ai = scored_filing["ai_analysis"]
        scored_vals = [m["score"] for m in ai["measures"] if m["status"] == "scored"]
        avg_score = f"{sum(scored_vals) / len(scored_vals):.1f}/10" if scored_vals else "—"
        lines.append(
            f"**Filing:** FY{scored_filing['fiscal_year']} ({scored_filing['period_end']}) · "
            f"**Composite Score:** {avg_score} ({len(scored_vals)}/{len(ai['measures'])} scored) · "
            f"**Model:** `{ai.get('model') or 'rule'}`"
        )
        lines.append("")
        for m in ai["measures"]:
            name = measures_meta.get(m["measure_id"], m["measure_id"])
            score_str = f"{m['score']}/10" if m["status"] == "scored" else m["status"]
            lines.append(f"### {name} — **{score_str}** ({m['confidence']} confidence)")
            lines.append(f"{m['summary']}")
            for ev in m.get("evidence", []):
                sec = ev["section_id"].replace("item_", "Item ").upper()
                loc = f"*{sec} (chars {ev['char_start']}–{ev['char_end']})*"
                lines.append(f'> "{ev["quote"]}" — {loc}')
            lines.append("")
    else:
        lines.append("_No verified AI analysis exported for this company yet._")
        lines.append("")

    # Consistency checks
    lines.append("## Accounting Consistency Checks")
    lines.append("")
    for chk in card.get("checks", []):
        fy_chk = f"FY{chk['fiscal_year']} {chk['name']}"
        lines.append(f"- **{fy_chk}**: `{chk['status']}` — {chk['detail']}")
    lines.append("")
    return "\n".join(lines)


def export_csv_financials(ticker: str, paths: Paths | None = None) -> str:
    """Export all fiscal years' line items and ratios for ``ticker`` as CSV."""
    ticker = ticker.strip().upper()
    paths = paths or Paths()
    card_path = paths.cards / f"{ticker}.json"
    if not card_path.exists():
        raise FileNotFoundError(f"No exported company card found for {ticker} at {card_path}")
    card = read_json(card_path)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ticker",
            "fiscal_year",
            "period_end",
            "kind",
            "metric",
            "value",
            "unit",
            "status",
            "tag",
            "source_accession",
        ]
    )
    for y in card.get("financials", []):
        for kind, bucket in (("line_item", "line_items"), ("ratio", "ratios")):
            for metric, m in y.get(bucket, {}).items():
                writer.writerow(
                    [
                        ticker,
                        y["fiscal_year"],
                        y["period_end"],
                        kind,
                        metric,
                        m.get("value"),
                        m.get("unit"),
                        m.get("status"),
                        m.get("tag") or "",
                        m.get("source_accession") or "",
                    ]
                )
    return buf.getvalue()


def run_sql_query(
    sql: str,
    db_path: Path | None = None,
    fmt: Literal["table", "csv", "json"] = "table",
) -> str:
    """Execute a read-only SQL query against ``analyst.duckdb`` and format the output."""
    db_path = db_path or (ROOT / "data" / "processed" / "analyst.duckdb")
    if not db_path.exists():
        raise FileNotFoundError(
            f"DuckDB database not found at {db_path}. Run `glaza extract` first."
        )
    with duckdb.connect(str(db_path), read_only=True) as con:
        rel = con.execute(sql)
        cols = [d[0] for d in rel.description] if rel.description else []
        rows = rel.fetchall()

    if fmt == "json":
        records = [dict(zip(cols, row, strict=True)) for row in rows]
        return json.dumps(records, indent=2, default=str)
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        if cols:
            writer.writerow(cols)
        for row in rows:
            writer.writerow(row)
        return buf.getvalue()

    # Clean fixed-width table
    if not cols:
        return "(no columns returned)"
    str_rows = [["" if v is None else str(v) for v in r] for r in rows]
    widths = [max([len(c)] + [len(r[i]) for r in str_rows]) for i, c in enumerate(cols)]
    header = " | ".join(c.ljust(widths[i]) for i, c in enumerate(cols))
    sep = "-+-".join("-" * widths[i] for i in range(len(cols)))
    body = [" | ".join(r[i].ljust(widths[i]) for i in range(len(cols))) for r in str_rows]
    return "\n".join([header, sep, *body])
