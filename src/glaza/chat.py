"""Verified 'Ask the 10-K' Q&A over Glaza SEC filings, XBRL numbers, and market metrics."""

from __future__ import annotations

import json
import re
from typing import Any

from .config import Config
from .filings import filing_dir, stored_filings
from .jobs import Paths
from .llm_runner import complete_structured
from .measures import SECTION_IDS
from .output import _find_paragraph_context
from .sections import load_sections
from .verify import locate

TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
TICKER_TOKEN_RE = re.compile(r"\b([A-Z]{1,5}(?:-[A-Z])?)\b")
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "what", "which", "who", "how", "why", "when", "does", "did",
    "about", "into", "over", "most", "their", "they", "them", "its", "more",
    "than", "compare", "between", "across", "company", "companies", "risk",
    "risks", "filing", "10k",
}

CHAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answer", "key_numbers", "citations", "follow_ups"],
    "properties": {
        "answer": {"type": "string"},
        "key_numbers": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["ticker", "label", "value"],
                "properties": {
                    "ticker": {"type": "string"},
                    "label": {"type": "string"},
                    "value": {"type": "string"},
                },
            },
        },
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["ticker", "fiscal_year", "section_id", "quote", "note"],
                "properties": {
                    "ticker": {"type": "string"},
                    "fiscal_year": {"type": "integer"},
                    "section_id": {"type": "string", "enum": SECTION_IDS},
                    "quote": {"type": "string"},
                    "note": {"type": "string"},
                },
            },
        },
        "follow_ups": {"type": "array", "items": {"type": "string"}},
    },
}


def _query_tokens(text: str) -> set[str]:
    return {t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS}


def select_tickers_for_question(
    question: str,
    explicit_tickers: list[str] | None,
    screener_rows: list[dict[str, Any]],
) -> list[str]:
    """Resolve explicit tickers or match tickers/names from the question."""
    known = {r["ticker"]: r for r in screener_rows}
    if explicit_tickers:
        picked = []
        for t in explicit_tickers:
            u = str(t).strip().upper()
            if u and u in known and u not in picked:
                picked.append(u)
        if picked:
            return picked[:5]

    matched: list[str] = []
    for cand in TICKER_TOKEN_RE.findall(question.upper()):
        if cand in known and cand not in matched:
            matched.append(cand)
    q_low = question.lower()
    for t, row in known.items():
        if t in matched:
            continue
        name = str(row.get("name") or "").lower()
        first_word = re.split(r"[\s,./]+", name)[0] if name else ""
        if len(first_word) >= 4 and re.search(rf"\b{re.escape(first_word)}\b", q_low):
            matched.append(t)

    if matched:
        return matched[:5]
    # Default research sample: top 5 by AI composite / market cap
    ranked = sorted(
        screener_rows,
        key=lambda r: ((r.get("ai_composite") or 0.0), (r.get("market_cap") or 0.0)),
        reverse=True,
    )
    return [r["ticker"] for r in ranked[:4]]


def retrieve_passages(
    ticker: str,
    question: str,
    paths: Paths,
    char_budget: int = 5500,
) -> tuple[int | None, list[dict[str, Any]]]:
    """Select the highest-overlap 10-K paragraphs for ``ticker`` from its newest filing."""
    metas = sorted(
        stored_filings(ticker, paths.filings), key=lambda m: m["fiscal_year"], reverse=True
    )
    if not metas:
        return None, []
    fy = metas[0]["fiscal_year"]
    sec_path = filing_dir(ticker, fy, paths.filings) / "sections.json"
    if not sec_path.exists():
        return fy, []
    parsed = load_sections(sec_path)
    q_toks = _query_tokens(question)

    scored_paras: list[tuple[float, str, str]] = []
    for sid in ("item_1a", "item_7", "item_1", "item_1c", "item_3", "item_7a"):
        sec = parsed.sections.get(sid)
        if sec is None or not sec.text:
            continue
        paras = (
            [sec.text[p["start"] : p["end"]] for p in sec.paragraphs]
            if sec.paragraphs
            else sec.text.splitlines()
        )
        for p in paras:
            clean = " ".join(p.split())
            if len(clean) < 100:
                continue
            ptoks = set(TOKEN_RE.findall(clean.lower()))
            overlap = len(q_toks & ptoks) if q_toks else 0
            # Light preference for risk factors & MD&A plus dense prose
            boost = 0.25 if sid in {"item_1a", "item_7"} else 0.05
            score = overlap + boost + min(len(clean), 800) / 4000.0
            scored_paras.append((score, sid, p.strip()))

    scored_paras.sort(key=lambda item: item[0], reverse=True)
    picked: list[dict[str, Any]] = []
    used = 0
    for _, sid, raw_para in scored_paras:
        if used + len(raw_para) > char_budget and picked:
            continue
        picked.append({"section_id": sid, "text": raw_para[:2200]})
        used += min(len(raw_para), 2200)
        if used >= char_budget:
            break
    return fy, picked


def verify_citations(
    raw_citations: list[dict[str, Any]],
    paths: Paths,
) -> tuple[list[dict[str, Any]], int]:
    """Deterministically verify every quote against ``sections.json`` and attach context."""
    verified: list[dict[str, Any]] = []
    dropped = 0
    section_cache: dict[tuple[str, int], Any] = {}

    for c in raw_citations:
        ticker = str(c.get("ticker") or "").strip().upper()
        fy = c.get("fiscal_year")
        sid = str(c.get("section_id") or "").strip()
        quote = str(c.get("quote") or "").strip()
        if not (ticker and isinstance(fy, int) and sid in SECTION_IDS and quote):
            dropped += 1
            continue
        key = (ticker, fy)
        if key not in section_cache:
            sp = filing_dir(ticker, fy, paths.filings) / "sections.json"
            section_cache[key] = load_sections(sp) if sp.exists() else None
        parsed = section_cache[key]
        sec = parsed.sections.get(sid) if parsed else None
        if sec is None:
            dropped += 1
            continue
        hit = locate(quote, sec.text)
        if hit is None:
            dropped += 1
            continue
        start, end = hit
        ctx = _find_paragraph_context(sec, start, end)
        verified.append(
            {
                "ticker": ticker,
                "fiscal_year": fy,
                "section_id": sid,
                "quote": sec.text[start:end],
                "char_start": start,
                "char_end": end,
                "context": ctx,
                "note": str(c.get("note") or ""),
                "verified": True,
            }
        )
    return verified, dropped


def _screener_summary(rows: list[dict[str, Any]], tickers: list[str]) -> str:
    by_t = {r["ticker"]: r for r in rows}
    lines = []
    for t in tickers:
        r = by_t.get(t)
        if not r:
            continue
        lines.append(
            f"{t} ({r.get('name')}, {r.get('sector')}): FY{r.get('latest_fy')} "
            f"rev={r.get('revenue')}, ni={r.get('net_income')}, fcf={r.get('free_cash_flow')}, "
            f"rev_cagr={r.get('revenue_cagr')}, op_margin={r.get('operating_margin')}, "
            f"roe={r.get('roe')}, ai_score={r.get('ai_composite')} (delta={r.get('ai_delta')}), "
            f"price={r.get('price')}, mcap={r.get('market_cap')}, glaza_pe={r.get('glaza_pe')}, "
            f"fcf_yield={r.get('glaza_fcf_yield')}, insider={r.get('insider_signal')}, "
            f"item_1a_churn_pct={r.get('risk_churn_pct')}"
        )
    return "\n".join(lines)


def answer_question(
    question: str,
    tickers: list[str] | None,
    mode: str,
    cfg: Config,
    paths: Paths,
    provider: str = "auto",
    history: list[dict[str, Any]] | None = None,
    session=None,
) -> dict[str, Any]:
    """Answer an analyst question using deterministic data + verbatim-verified 10-K quotes."""
    q = question.strip()
    if not q:
        raise ValueError("Question cannot be empty.")

    screener_path = cfg.paths.web_data / "screener.json"
    screener_rows = (
        json.loads(screener_path.read_text(encoding="utf-8")).get("companies", [])
        if screener_path.exists()
        else []
    )
    target_tickers = select_tickers_for_question(q, tickers, screener_rows)
    per_ticker_budget = max(3500, min(9000, 22000 // max(1, len(target_tickers))))

    passage_blocks: list[str] = []
    for t in target_tickers:
        fy, passages = retrieve_passages(t, q, paths, char_budget=per_ticker_budget)
        if not passages:
            continue
        for p in passages:
            passage_blocks.append(
                f'<passage ticker="{t}" fiscal_year="{fy}" section_id="{p["section_id"]}">\n'
                f"{p['text']}\n</passage>"
            )

    history_text = ""
    if history:
        turns = [
            f"{m.get('role', 'user').upper()}: {str(m.get('text', ''))[:500]}"
            for m in history[-4:]
        ]
        history_text = "\n\nRecent conversation:\n" + "\n".join(turns)

    system = (
        "You are Glaza, an institutional equity research assistant analyzing SEC Form 10-K "
        "filings.\n"
        "Rules:\n"
        "1. Ground every numeric claim in <structured_metrics> and every qualitative claim "
        "in <filings>.\n"
        "2. For every citation, copy quote CHARACTER-FOR-CHARACTER from a single <passage> block, "
        "strictly <= 35 words, with exact ticker, fiscal_year, and section_id.\n"
        "3. Never fabricate quotes, numbers, or filings that are not provided.\n"
        "4. Return crisp, analytical prose plus 2-3 high-value follow-up questions."
    )
    user = (
        f"Mode: {mode}\n"
        f"Question: {q}{history_text}\n\n"
        f"<structured_metrics>\n{_screener_summary(screener_rows, target_tickers)}\n"
        f"</structured_metrics>\n\n"
        f"<filings>\n" + "\n".join(passage_blocks) + "\n</filings>"
    )

    raw_resp, meta = complete_structured(
        system, user, CHAT_SCHEMA, cfg, paths, provider=provider, session=session, job_tag="chat"
    )
    verified_cites, dropped = verify_citations(raw_resp.get("citations") or [], paths)
    return {
        "answer": raw_resp.get("answer") or "",
        "key_numbers": raw_resp.get("key_numbers") or [],
        "citations": verified_cites,
        "follow_ups": raw_resp.get("follow_ups") or [],
        "meta": {
            "tickers": target_tickers,
            "mode": mode,
            "unverified_dropped": dropped,
            **meta,
        },
    }
