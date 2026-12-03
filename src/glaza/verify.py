"""Check the AI's answer before anything is saved. Deterministic.

The rule: a score is saved only if EVERY quote it cites is a real substring of the section
it names. Typography is forgiven when locating a quote (curly vs straight quotes, dash
types, repeated spaces), but what is saved is always the filing's own characters, so the
saved quote is a true substring and ``char_start``/``char_end`` point at it.
"""

from __future__ import annotations

import re
from typing import Any

from .measures import Measure
from .sections import ParsedFiling

MAX_QUOTE_WORDS = 40
_SAME = {
    "‘": "'",
    "’": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "‐": "-",
    "‑": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "−": "-",
    "\xa0": " ",
    "\u2009": " ",
}


def _fold(text: str) -> tuple[str, list[int]]:
    """Typography-folded text plus, for each folded character, its original index."""
    out, index = [], []
    for i, ch in enumerate(text):
        ch = _SAME.get(ch, ch)
        if ch.isspace():
            if out and out[-1] == " ":
                continue
            ch = " "
        out.append(ch)
        index.append(i)
    return "".join(out), index


def locate(quote: str, text: str) -> tuple[int, int] | None:
    """(start, end) of the quote in the section text, or None. Never fuzzy."""
    quote = quote.strip()
    if not quote:
        return None
    start = text.find(quote)
    if start >= 0:
        return start, start + len(quote)
    folded, index = _fold(text)
    needle = _fold(quote)[0].strip()
    at = folded.find(needle) if needle else -1
    if at < 0:
        return None
    return index[at], index[at + len(needle) - 1] + 1


def sentence_count(text: str) -> int:
    t = re.sub(r"\b(?:U\.S\.|Inc\.|Corp\.|Co\.|vs\.|e\.g\.|i\.e\.|No\.|approx\.)", "X", text)
    return len(re.findall(r"[.!?](?=\s|$)", t)) or (1 if t.strip() else 0)


def check_measure(
    raw: dict[str, Any], measure: Measure, parsed: ParsedFiling
) -> tuple[dict[str, Any] | None, str]:
    """(clean result, "") when acceptable, otherwise (None, reason)."""
    status = raw.get("status")
    summary = str(raw.get("summary") or "").strip()
    confidence = raw.get("confidence")
    if status not in ("scored", "not_disclosed"):
        return None, f"status must be scored or not_disclosed, got {status!r}"
    if confidence not in ("low", "medium", "high"):
        return None, f"confidence must be low, medium or high, got {confidence!r}"
    if not summary:
        return None, "summary is empty"
    if sentence_count(summary) > 2:
        return None, "summary is longer than 2 sentences"

    evidence = raw.get("evidence") or []
    score = raw.get("score")
    if status == "not_disclosed":
        if score is not None:
            return None, "not_disclosed must have score null"
        return {
            "measure_id": measure.id,
            "status": status,
            "score": None,
            "summary": summary,
            "confidence": confidence,
            "evidence": [],
        }, ""

    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 10:
        return None, f"score must be an integer from 0 to 10, got {score!r}"
    if not 1 <= len(evidence) <= 3:
        return None, f"a score needs 1 to 3 pieces of evidence, got {len(evidence)}"
    clean = []
    for e in evidence:
        sid, quote = e.get("section_id"), str(e.get("quote") or "")
        sec = parsed.sections.get(sid)
        if sec is None:
            return None, f"section {sid!r} does not exist in this filing"
        if sid not in measure.sections_to_read:
            return None, f"section {sid} is not one this measure reads"
        if len(quote.split()) > MAX_QUOTE_WORDS:
            return None, f"quote longer than {MAX_QUOTE_WORDS} words: {quote[:60]!r}..."
        span = locate(quote, sec.text)
        if span is None:
            return None, f"quote not found in {sid}: {quote[:80]!r}"
        clean.append(
            {
                "section_id": sid,
                "quote": sec.text[span[0] : span[1]],
                "char_start": span[0],
                "char_end": span[1],
            }
        )
    return {
        "measure_id": measure.id,
        "status": "scored",
        "score": score,
        "summary": summary,
        "confidence": confidence,
        "evidence": clean,
    }, ""


def check_answer(
    answer: Any, measures: list[Measure], parsed: ParsedFiling
) -> tuple[list[dict], dict[str, str]]:
    """Split a whole answer into accepted results and {measure_id: why rejected}."""
    items = answer.get("measures") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return [], {m.id: "answer is not an object with a 'measures' list" for m in measures}
    by_id: dict[str, dict] = {}
    for item in items:
        if isinstance(item, dict) and item.get("measure_id") not in by_id:
            by_id[item.get("measure_id")] = item
    accepted, rejected = [], {}
    for m in measures:
        if m.id not in by_id:
            rejected[m.id] = "missing from the answer"
            continue
        result, why = check_measure(by_id[m.id], m, parsed)
        if result is None:
            rejected[m.id] = why
        else:
            accepted.append(result)
    return accepted, rejected
