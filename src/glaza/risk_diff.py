"""Deterministic YoY 10-K text diff (Item 1A Risk Factors & Item 7 MD&A)."""

from __future__ import annotations

import difflib
import re
from datetime import datetime, timezone
from typing import Any

from .config import Config
from .filings import filing_dir, stored_filings
from .jobs import Paths, write_json
from .sections import load_sections

TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
PAGE_OR_HDR_RE = re.compile(r"^(\d+|table of contents|item\s+\d+[a-z]?\.?)$", re.I)
MAX_PER_BUCKET = 15


def _substantive_paragraphs(sec) -> list[str]:
    if sec is None or not sec.text:
        return []
    raw_paras = (
        [sec.text[p["start"] : p["end"]] for p in sec.paragraphs]
        if sec.paragraphs
        else sec.text.splitlines()
    )
    out: list[str] = []
    seen: set[str] = set()
    for p in raw_paras:
        cleaned = " ".join(p.split())
        if len(cleaned) < 120:
            continue
        if PAGE_OR_HDR_RE.match(cleaned):
            continue
        norm = cleaned.lower()
        if norm in seen:
            continue
        seen.add(norm)
        out.append(cleaned)
    return out


def _tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall(text.lower()))


def _word_diff_segments(old_text: str, new_text: str) -> list[list[str]]:
    """Build compact inline word diff segments ``[["eq"|"del"|"ins", text], ...]``."""
    old_words = old_text.split()
    new_words = new_text.split()
    sm = difflib.SequenceMatcher(None, old_words, new_words, autojunk=False)
    segs: list[list[str]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            segs.append(["eq", " ".join(old_words[i1:i2])])
        elif tag == "delete":
            segs.append(["del", " ".join(old_words[i1:i2])])
        elif tag == "insert":
            segs.append(["ins", " ".join(new_words[j1:j2])])
        else:
            segs.append(["del", " ".join(old_words[i1:i2])])
            segs.append(["ins", " ".join(new_words[j1:j2])])
    return segs


def diff_paragraphs(prev_paras: list[str], curr_paras: list[str]) -> dict[str, Any]:
    """Compare two lists of substantive paragraphs deterministically."""
    prev_toks = [_tokens(p) for p in prev_paras]
    curr_toks = [_tokens(p) for p in curr_paras]
    prev_norm = [p.lower() for p in prev_paras]

    # Exact fast-pass first
    norm_to_prev: dict[str, int] = {}
    for idx, norm in enumerate(prev_norm):
        norm_to_prev.setdefault(norm, idx)

    matched_prev: set[int] = set()
    unmatched_curr_indices: list[int] = []
    unchanged_count = 0

    for j, cp in enumerate(curr_paras):
        pi = norm_to_prev.get(cp.lower())
        if pi is not None and pi not in matched_prev:
            matched_prev.add(pi)
            unchanged_count += 1
        else:
            unmatched_curr_indices.append(j)

    added: list[dict[str, Any]] = []
    modified: list[dict[str, Any]] = []

    for j in unmatched_curr_indices:
        ct = curr_toks[j]
        cp = curr_paras[j]
        # Candidate shortlist by Jaccard overlap
        candidates: list[tuple[float, int]] = []
        for i, pt in enumerate(prev_toks):
            if i in matched_prev or not (ct or pt):
                continue
            inter = len(ct & pt)
            if inter == 0:
                continue
            jac = inter / len(ct | pt)
            if jac >= 0.22:
                candidates.append((jac, i))
        candidates.sort(reverse=True)

        best_sim = 0.0
        best_i = -1
        for _, i in candidates[:5]:
            sim = difflib.SequenceMatcher(None, prev_paras[i].lower(), cp.lower()).ratio()
            if sim > best_sim:
                best_sim = sim
                best_i = i

        if best_i >= 0 and best_sim >= 0.88:
            matched_prev.add(best_i)
            unchanged_count += 1
        elif best_i >= 0 and best_sim >= 0.45:
            matched_prev.add(best_i)
            modified.append(
                {
                    "similarity": round(best_sim, 3),
                    "before": prev_paras[best_i],
                    "after": cp,
                    "segments": _word_diff_segments(prev_paras[best_i], cp),
                }
            )
        else:
            added.append({"text": cp})

    removed = [
        {"text": prev_paras[i]}
        for i in range(len(prev_paras))
        if i not in matched_prev
    ]

    denom = max(1, len(curr_paras) + len(removed))
    churn_pct = round(((len(added) + len(removed) + len(modified)) / denom) * 100, 1)
    modified.sort(key=lambda m: m["similarity"])
    return {
        "counts": {
            "prev_paragraphs": len(prev_paras),
            "curr_paragraphs": len(curr_paras),
            "added": len(added),
            "removed": len(removed),
            "modified": len(modified),
            "unchanged": unchanged_count,
            "churn_pct": churn_pct,
        },
        "added": added[:MAX_PER_BUCKET],
        "removed": removed[:MAX_PER_BUCKET],
        "modified": modified[:MAX_PER_BUCKET],
    }


def compute_company_diff(ticker: str, paths: Paths) -> dict[str, Any]:
    """Compute YoY Item 1A and Item 7 diff between the latest two stored 10-Ks."""
    metas = sorted(
        stored_filings(ticker, paths.filings), key=lambda m: m["fiscal_year"], reverse=True
    )
    if len(metas) < 2:
        return {
            "ticker": ticker,
            "available": False,
            "reason": "Need at least two parsed 10-K filings for a YoY comparison.",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "sections": {},
        }
    curr_meta, prev_meta = metas[0], metas[1]
    curr_sec_path = filing_dir(ticker, curr_meta["fiscal_year"], paths.filings) / "sections.json"
    prev_sec_path = filing_dir(ticker, prev_meta["fiscal_year"], paths.filings) / "sections.json"
    if not (curr_sec_path.exists() and prev_sec_path.exists()):
        return {
            "ticker": ticker,
            "available": False,
            "reason": "Parsed sections.json missing for latest two filings.",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "sections": {},
        }
    curr_parsed = load_sections(curr_sec_path)
    prev_parsed = load_sections(prev_sec_path)

    sections_out: dict[str, Any] = {}
    for sid in ("item_1a", "item_7"):
        prev_p = _substantive_paragraphs(prev_parsed.sections.get(sid))
        curr_p = _substantive_paragraphs(curr_parsed.sections.get(sid))
        sections_out[sid] = diff_paragraphs(prev_p, curr_p)

    return {
        "ticker": ticker,
        "available": True,
        "current_fiscal_year": curr_meta["fiscal_year"],
        "previous_fiscal_year": prev_meta["fiscal_year"],
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "sections": sections_out,
    }


def export_all_diffs(
    cfg: Config, paths: Paths | None = None, tickers: list[str] | None = None
) -> dict[str, Any]:
    """Build and write ``web/data/diffs/<TICKER>.json`` for all configured companies."""
    paths = paths or Paths()
    out_dir = cfg.paths.web_data / "diffs"
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = [t.upper() for t in (tickers or cfg.universe.tickers)]
    summary: dict[str, Any] = {}
    for ticker in wanted:
        doc = compute_company_diff(ticker, paths)
        write_json(out_dir / f"{ticker}.json", doc)
        sec1a = (doc.get("sections") or {}).get("item_1a", {}).get("counts", {})
        summary[ticker] = {
            "available": doc.get("available", False),
            "item_1a_churn_pct": sec1a.get("churn_pct"),
            "item_1a_added": sec1a.get("added", 0),
        }
    return {"companies_diffed": len(wanted), "summary": summary}
