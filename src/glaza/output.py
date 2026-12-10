"""Build ``output/{ticker}.json`` from stored filings, V1 numbers, and verified AI results.

Enriches each evidence item with paragraph context (``before``, ``paragraph``, ``after``)
when the parsed 10-K section is on disk so the static Quote Viewer works offline and on
GitHub Pages.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .config import ROOT
from .filings import filing_dir, stored_filings
from .jobs import Paths, load_verified, read_json, write_json
from .measures import load_measures
from .sections import ParsedFiling, Section, load_sections

OUTPUT = ROOT / "output"
WEB_ANALYSIS = ROOT / "web" / "data" / "analysis"
SCHEMA = ROOT / "schema" / "analysis.schema.json"
MEASURE_FIELDS = [
    "measure_id",
    "status",
    "score",
    "summary",
    "confidence",
    "evidence",
    "model",
    "prompt_version",
    "generated_at",
    "runner",
    "context_mode",
    "attempts",
]
CONTEXT_BOUND = 1200


def validate(doc: dict[str, Any], schema_path: Path = SCHEMA) -> list[str]:
    v = Draft202012Validator(
        read_json(schema_path), format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in v.iter_errors(doc)]


def _clip(text: str, limit: int = CONTEXT_BOUND, from_end: bool = False) -> str:
    if len(text) <= limit:
        return text
    return ("…" + text[-(limit - 1) :]) if from_end else (text[: limit - 1] + "…")


def _find_paragraph_context(sec: Section, char_start: int, char_end: int) -> dict[str, Any] | None:
    """Locate the containing paragraph plus neighboring paragraphs for a quote span."""
    if char_start < 0 or char_end > len(sec.text) or char_start >= char_end:
        return None
    paras = sec.paragraphs
    if not paras:
        paras = []
        pos = 0
        for idx, block in enumerate(sec.text.split("\n")):
            paras.append(
                {"id": f"{sec.section_id}-p{idx:04d}", "start": pos, "end": pos + len(block)}
            )
            pos += len(block) + 1
    for idx, p in enumerate(paras):
        if p["start"] <= char_start and char_end <= p["end"]:
            para_text = sec.text[p["start"] : p["end"]]
            before = sec.text[paras[idx - 1]["start"] : paras[idx - 1]["end"]] if idx > 0 else ""
            after = (
                sec.text[paras[idx + 1]["start"] : paras[idx + 1]["end"]]
                if idx + 1 < len(paras)
                else ""
            )
            return {
                "before": _clip(before, from_end=True),
                "paragraph": para_text,
                "after": _clip(after, from_end=False),
                "quote_start_in_paragraph": char_start - p["start"],
                "quote_end_in_paragraph": char_end - p["start"],
            }
    # Fallback if a quote spanned across a line break inside sec.text
    start_win = max(0, char_start - 350)
    end_win = min(len(sec.text), char_end + 350)
    snippet = sec.text[start_win:end_win]
    return {
        "before": "",
        "paragraph": snippet,
        "after": "",
        "quote_start_in_paragraph": char_start - start_win,
        "quote_end_in_paragraph": char_end - start_win,
    }


def enrich_evidence_context(measures: list[dict], parsed: ParsedFiling | None) -> list[dict]:
    if parsed is None:
        return measures
    enriched = []
    for m in measures:
        ev_out = []
        for e in m.get("evidence") or []:
            item = dict(e)
            sec = parsed.sections.get(e["section_id"])
            if sec is not None and "context" not in item:
                ctx = _find_paragraph_context(sec, e["char_start"], e["char_end"])
                if ctx is not None:
                    item["context"] = ctx
            ev_out.append(item)
        enriched.append({**m, "evidence": ev_out})
    return enriched


def analysis_block(
    results: dict[str, dict],
    order: dict[str, int],
    old: dict | None,
    parsed: ParsedFiling | None = None,
) -> dict | None:
    merged = {m["measure_id"]: m for m in (old or {}).get("measures", [])}
    for mid, r in results.items():
        if mid not in merged or merged[mid]["status"] == "needs_review":
            merged[mid] = {k: r[k] for k in MEASURE_FIELDS}
    if not merged:
        return None
    measures = sorted(merged.values(), key=lambda m: order.get(m["measure_id"], 999))
    measures = enrich_evidence_context(measures, parsed)
    ai = [m for m in measures if m["runner"] != "rule"]
    models = Counter(m["model"] for m in ai)
    return {
        "model": models.most_common(1)[0][0] if models else None,
        "prompt_version": Counter(m["prompt_version"] for m in measures).most_common(1)[0][0],
        "generated_at": max(m["generated_at"] for m in measures),
        "measures": measures,
    }


def build_output(
    ticker: str,
    paths: Paths,
    output_dir: Path = OUTPUT,
    web_dir: Path | None = WEB_ANALYSIS,
    schema_path: Path = SCHEMA,
) -> dict:
    card = read_json(paths.cards / f"{ticker}.json")
    years = {y["fiscal_year"]: y for y in card["financials"]}
    out_path = output_dir / f"{ticker}.json"
    old = read_json(out_path) if out_path.exists() else {"filings": []}
    old_by_acc = {f["accession_number"]: f for f in old["filings"]}
    order = {m.id: i for i, m in enumerate(load_measures(include_disabled=True))}

    filings = []
    seen = set()
    for meta in stored_filings(ticker, paths.filings):
        acc, fy = meta["accession_number"], meta["fiscal_year"]
        seen.add(acc)
        prev = old_by_acc.get(acc, {})
        sec_path = filing_dir(ticker, fy, paths.filings) / "sections.json"
        parsed = load_sections(sec_path) if sec_path.exists() else None
        filings.append(
            {
                "fiscal_year": fy,
                "accession_number": acc,
                "filing_date": meta["filing_date"],
                "period_end": meta["report_date"],
                "source_url": meta["source_url"],
                "amendments": meta["amendments"],
                "financials": prev.get("financials") or years.get(fy),
                "ai_analysis": analysis_block(
                    load_verified(ticker, fy, paths), order, prev.get("ai_analysis"), parsed
                ),
            }
        )
    filings += [f for a, f in old_by_acc.items() if a not in seen]
    filings.sort(key=lambda f: f["fiscal_year"], reverse=True)

    i = card["identity"]
    doc = {
        "schema_version": "2.0",
        "company": {
            "ticker": ticker,
            "cik": f"{i['filings_cik']:010d}",
            "name": i["name"],
            "sector": i["sector"],
        },
        "filings": filings,
    }
    errors = validate(doc, schema_path)
    if errors:
        raise ValueError(f"{ticker}: not saved, {len(errors)} schema errors, e.g. {errors[:3]}")
    write_json(out_path, doc)
    if web_dir is not None:
        write_json(web_dir / f"{ticker}.json", doc)
        write_web_summary(output_dir, web_dir)
    return doc


def _filing_composite(filing: dict[str, Any] | None) -> float | None:
    ms = ((filing or {}).get("ai_analysis") or {}).get("measures") or []
    vals = [m["score"] for m in ms if m.get("status") == "scored" and m.get("score") is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def write_web_summary(output_dir: Path = OUTPUT, web_dir: Path = WEB_ANALYSIS) -> None:
    """Latest fiscal year per company plus 2Y composite delta when prior year is scored."""
    out = {}
    if output_dir.exists():
        for path in sorted(output_dir.glob("*.json")):
            data = read_json(path)
            filings = data.get("filings") or []
            if not filings:
                continue
            scored = [f for f in filings if _filing_composite(f) is not None]
            latest = scored[0] if scored else filings[0]
            prior = scored[1] if len(scored) > 1 else None
            comp = _filing_composite(latest)
            p_comp = _filing_composite(prior)
            delta = round(comp - p_comp, 2) if (comp is not None and p_comp is not None) else None
            out[path.stem] = {
                "fiscal_year": latest["fiscal_year"],
                "composite": comp,
                "prior_fiscal_year": prior["fiscal_year"] if prior else None,
                "prior_composite": p_comp,
                "composite_delta": delta,
                "measures": {
                    m["measure_id"]: [m["status"], m["score"]]
                    for m in (latest["ai_analysis"] or {}).get("measures", [])
                },
            }
    write_json(web_dir / "summary.json", out)


def write_web_measures(web_dir: Path = WEB_ANALYSIS) -> None:
    write_json(
        web_dir / "measures.json",
        {"measures": [m.model_dump(mode="json") for m in load_measures(include_disabled=True)]},
    )


def coverage(tickers: list[str], output_dir: Path = OUTPUT) -> dict[str, int]:
    enabled = {m.id for m in load_measures()}
    c: Counter = Counter()
    for t in tickers:
        path = output_dir / f"{t}.json"
        if not path.exists():
            continue
        for f in read_json(path)["filings"]:
            c["company_years"] += 1
            got = {m["measure_id"]: m for m in (f["ai_analysis"] or {}).get("measures", [])}
            for mid in enabled:
                c[got[mid]["status"] if mid in got else "pending"] += 1
    return dict(c)
