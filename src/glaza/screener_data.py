"""Build unified ``web/data/screener.json`` across fundamentals, AI scores, market & insiders."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Config
from .jobs import write_json


def _read_opt(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _metric_val(fy: dict[str, Any] | None, key: str) -> float | None:
    if not fy:
        return None
    m = (fy.get("line_items") or {}).get(key) or (fy.get("ratios") or {}).get(key)
    if not m or m.get("status") == "not_meaningful":
        return None
    return m.get("value")


def _ai_composite(filing: dict[str, Any] | None) -> tuple[float | None, int]:
    ms = ((filing or {}).get("ai_analysis") or {}).get("measures") or []
    scored = [m["score"] for m in ms if m.get("status") == "scored" and m.get("score") is not None]
    if not scored:
        return None, 0
    return round(sum(scored) / len(scored), 2), len(scored)


def _cagr(card: dict[str, Any], key: str = "revenue") -> float | None:
    fins = card.get("financials") or []
    vals = [(f["fiscal_year"], _metric_val(f, key)) for f in fins]
    vals = [(y, v) for y, v in vals if v is not None and v > 0]
    if len(vals) < 2:
        return None
    vals.sort(key=lambda pair: pair[0])
    y0, v0 = vals[0]
    y1, v1 = vals[-1]
    span = y1 - y0
    if span <= 0 or v0 <= 0:
        return None
    return round((v1 / v0) ** (1.0 / span) - 1.0, 4)


def build_screener(cfg: Config) -> dict[str, Any]:
    """Assemble ``web/data/screener.json`` joining all Glaza engines."""
    web_data = cfg.paths.web_data
    idx = _read_opt(web_data / "index.json") or {"companies": []}
    market = (_read_opt(web_data / "market.json") or {}).get("companies") or {}
    rows: list[dict[str, Any]] = []

    for entry in idx.get("companies", []):
        ticker = entry["ticker"]
        card = _read_opt(web_data / "companies" / f"{ticker}.json") or {}
        analysis = _read_opt(web_data / "analysis" / f"{ticker}.json") or {}
        ins = _read_opt(web_data / "insiders" / f"{ticker}.json") or {}
        diff = _read_opt(web_data / "diffs" / f"{ticker}.json") or {}

        latest_fin = (card.get("financials") or [None])[0]
        scored_filings = [
            f for f in (analysis.get("filings") or []) if _ai_composite(f)[0] is not None
        ]
        latest_ai_f = scored_filings[0] if scored_filings else None
        prior_ai_f = scored_filings[1] if len(scored_filings) > 1 else None
        ai_latest, ai_count = _ai_composite(latest_ai_f)
        ai_prior, _ = _ai_composite(prior_ai_f)
        ai_delta = (
            round(ai_latest - ai_prior, 2)
            if (ai_latest is not None and ai_prior is not None)
            else None
        )

        mq = market.get(ticker) or {}
        item_1a_counts = ((diff.get("sections") or {}).get("item_1a") or {}).get("counts") or {}
        rows.append(
            {
                "ticker": ticker,
                "name": entry.get("name") or (card.get("identity") or {}).get("name") or ticker,
                "sector": entry.get("sector") or (card.get("identity") or {}).get("sector"),
                "statement_type": entry.get("statement_type") or "standard",
                "latest_fy": entry.get("latest_fiscal_year"),
                "revenue": _metric_val(latest_fin, "revenue"),
                "net_income": _metric_val(latest_fin, "net_income"),
                "free_cash_flow": _metric_val(latest_fin, "free_cash_flow"),
                "revenue_yoy": _metric_val(latest_fin, "revenue_yoy"),
                "revenue_cagr": _cagr(card, "revenue"),
                "gross_margin": _metric_val(latest_fin, "gross_margin"),
                "operating_margin": _metric_val(latest_fin, "operating_margin"),
                "net_margin": _metric_val(latest_fin, "net_margin"),
                "roe": _metric_val(latest_fin, "roe"),
                "debt_to_equity": _metric_val(latest_fin, "debt_to_equity"),
                "ai_composite": ai_latest,
                "ai_scored_count": ai_count,
                "ai_latest_fy": latest_ai_f["fiscal_year"] if latest_ai_f else None,
                "ai_prior_composite": ai_prior,
                "ai_prior_fy": prior_ai_f["fiscal_year"] if prior_ai_f else None,
                "ai_delta": ai_delta,
                "price": mq.get("price"),
                "change_pct": mq.get("change_pct"),
                "market_cap": mq.get("market_cap"),
                "trailing_pe": mq.get("trailing_pe"),
                "glaza_pe": mq.get("glaza_pe"),
                "ev_to_ebitda": mq.get("ev_to_ebitda"),
                "glaza_fcf_yield": mq.get("glaza_fcf_yield"),
                "glaza_ev_to_fcf": mq.get("glaza_ev_to_fcf"),
                "beta": mq.get("beta"),
                "dividend_yield": mq.get("dividend_yield"),
                "insider_signal": ins.get("signal") or "Unknown",
                "insider_net_usd": ins.get("net_open_market_usd"),
                "risk_churn_pct": item_1a_counts.get("churn_pct"),
                "risk_added_count": item_1a_counts.get("added"),
            }
        )

    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "count": len(rows),
        "companies": rows,
    }
    write_json(web_data / "screener.json", payload)
    return payload
