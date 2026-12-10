"""Deterministic 10-Q quarterly XBRL extraction from cached SEC companyfacts."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from .config import Concept, Config, load_tag_map
from .fetch import SecClient
from .financials import (
    NOT_MEANINGFUL,
    FactIndex,
    Value,
    _split_tag,
    apply_not_meaningful,
    derive_line_items,
    facts_to_frame,
    growth,
    pick,
    safe_ratio,
)
from .jobs import write_json
from .universe import resolve_universe

log = logging.getLogger(__name__)
QUARTER_FORMS = {"10-Q", "10-Q/A"}
MIN_Q_DAYS, MAX_Q_DAYS = 75, 105


def _quarter_label(period_end: pd.Timestamp, fy: int | None, fp: str | None) -> str:
    if fp in {"Q1", "Q2", "Q3", "Q4"} and fy:
        return f"FY{fy} {fp}"
    q = (period_end.month - 1) // 3 + 1
    return f"{period_end.year} Q{q}"


def _ytd_quarter_fallback(
    df_q: pd.DataFrame,
    concept: Concept,
    period_end: pd.Timestamp,
) -> Value | None:
    """Compute standalone Q2/Q3 cash flows by differencing cumulative YTD 10-Q facts."""
    if concept.period != "duration" or concept.unit != "USD":
        return None
    for tag in concept.tags:
        taxonomy, name = _split_tag(tag)
        sub = df_q[
            (df_q["taxonomy"] == taxonomy)
            & (df_q["tag"] == name)
            & (df_q["unit"] == "USD")
            & df_q["start"].notna()
        ]
        cur_rows = sub[(sub["end"] == period_end) & ((sub["end"] - sub["start"]).dt.days > 110)]
        if cur_rows.empty:
            continue
        cur = cur_rows.iloc[0]
        start = cur["start"]
        prev_rows = sub[
            (sub["start"] == start)
            & (sub["end"] < period_end)
            & ((period_end - sub["end"]).dt.days.between(MIN_Q_DAYS, MAX_Q_DAYS))
        ].sort_values("end", ascending=False)
        if not prev_rows.empty:
            prev = prev_rows.iloc[0]
            return Value(
                float(cur["val"]) - float(prev["val"]),
                "USD",
                "derived",
                tag=tag,
                source_accession=str(cur["accn"]),
                source_filed=str(cur["filed"]),
                note=(
                    f"Derived as YTD ({period_end.date()}) minus prior YTD ({prev['end'].date()})."
                ),
            )
    return None


def _val_dict(v: Value) -> dict[str, Any]:
    return {
        "value": None if v.value is None else round(float(v.value), 4),
        "unit": v.unit,
        "status": v.status,
        "tag": v.tag,
        "note": v.note,
    }


def extract_quarterly_company(
    ticker: str,
    filings_cik: int,
    statement_type: str,
    cfg: Config,
    concepts: dict[str, Concept] | None = None,
    n_quarters: int = 8,
) -> dict[str, Any]:
    """Extract the newest ``n_quarters`` 10-Q periods from cached companyfacts JSON."""
    cf_path = cfg.paths.raw / "companyfacts" / f"CIK{filings_cik:010d}.json"
    if not cf_path.exists():
        raise FileNotFoundError(f"Missing companyfacts cache: {cf_path}")
    cf = json.loads(cf_path.read_text(encoding="utf-8"))
    concepts = concepts or load_tag_map()
    df_all = facts_to_frame(cf, concepts)
    df_q_all = df_all[df_all["form"].isin(QUARTER_FORMS)].copy()
    df_q_all = df_q_all.sort_values(["filed", "accn"], ascending=False, kind="stable")
    df_q_all = df_q_all.drop_duplicates(
        subset=["taxonomy", "tag", "unit", "start", "end"], keep="first"
    )

    days = (df_q_all["end"] - df_q_all["start"]).dt.days
    single_q = df_q_all[df_q_all["start"].isna() | days.between(MIN_Q_DAYS, MAX_Q_DAYS)].copy()
    idx = FactIndex(single_q)

    # Identify real 10-Q filing ends from duration revenue/net income facts (prevents stray dates)
    ends_meta: dict[pd.Timestamp, tuple[int | None, str | None, str | None]] = {}
    rev_tags = {_split_tag(t) for t in concepts["revenue"].tags + concepts["net_income"].tags}
    dur_q = single_q[single_q["start"].notna()]
    for _, r in dur_q.iterrows():
        if (r["taxonomy"], r["tag"]) not in rev_tags:
            continue
        pe = r["end"]
        if pe not in ends_meta or str(r["filed"]) > (ends_meta[pe][2] or ""):
            fy = int(r["fy"]) if pd.notna(r["fy"]) else None
            fp = str(r["fp"]) if pd.notna(r["fp"]) else None
            ends_meta[pe] = (fy, fp, str(r["filed"]))

    sorted_ends = sorted(ends_meta.keys(), reverse=True)[: n_quarters + 4]
    raw_items: dict[pd.Timestamp, dict[str, Value]] = {}
    for pe in sorted_ends:
        items: dict[str, Value] = {}
        for name, concept in concepts.items():
            if concept.period == "duration" and _split_tag(concept.tags[0])[0] == "dei":
                items[name] = Value(None, concept.unit, "missing")
                continue
            v = pick(idx, concept, pe, None)
            if not v.ok and name in {"operating_cash_flow", "capex"}:
                ytd_v = _ytd_quarter_fallback(df_q_all, concept, pe)
                if ytd_v is not None:
                    v = ytd_v
            items[name] = v
        derive_line_items(items)
        apply_not_meaningful(items, statement_type)  # type: ignore[arg-type]
        raw_items[pe] = items

    periods_out: list[dict[str, Any]] = []
    for pe in sorted_ends[:n_quarters]:
        items = raw_items[pe]
        # Find prior-year same quarter (350-380 days earlier)
        prior_pe = next(
            (cand for cand in sorted_ends if 345 <= (pe - cand).days <= 385),
            None,
        )
        prior_items = raw_items.get(prior_pe) if prior_pe is not None else None

        rev, ni = items["revenue"], items["net_income"]
        ocf, capex = items["operating_cash_flow"], items["capex"]
        fcf = (
            Value(ocf.value - capex.value, "USD", "computed")
            if (ocf.ok and capex.ok)
            else Value(None, "USD", "missing")
        )
        ratios = {
            "gross_margin": safe_ratio(items["gross_profit"], rev, "gross profit", "revenue"),
            "operating_margin": safe_ratio(
                items["operating_income"], rev, "operating income", "revenue"
            ),
            "net_margin": safe_ratio(ni, rev, "net income", "revenue"),
            "free_cash_flow": fcf,
            "revenue_yoy_q": growth(rev, (prior_items or {}).get("revenue"), "revenue"),
            "net_income_yoy_q": growth(ni, (prior_items or {}).get("net_income"), "net income"),
        }
        for name, reason in NOT_MEANINGFUL.get(statement_type, {}).items():
            if name in ratios:
                ratios[name] = Value(None, ratios[name].unit, "not_meaningful", note=reason)

        fy, fp, filed = ends_meta[pe]
        periods_out.append(
            {
                "label": _quarter_label(pe, fy, fp),
                "period_end": pe.strftime("%Y-%m-%d"),
                "filed": filed,
                "fiscal_year": fy,
                "fiscal_period": fp,
                "line_items": {
                    k: _val_dict(items[k])
                    for k in [
                        "revenue",
                        "cost_of_revenue",
                        "gross_profit",
                        "operating_income",
                        "net_income",
                        "eps_diluted",
                        "cash",
                        "total_debt",
                        "equity",
                        "total_assets",
                        "operating_cash_flow",
                        "capex",
                    ]
                    if k in items
                },
                "ratios": {k: _val_dict(v) for k, v in ratios.items()},
            }
        )

    return {
        "ticker": ticker,
        "statement_type": statement_type,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "quarters": periods_out,
    }


def export_all_quarterly(cfg: Config, tickers: list[str] | None = None) -> dict[str, int]:
    """Export ``web/data/quarterly/<TICKER>.json`` for all cached companies."""
    out_dir = cfg.paths.web_data / "quarterly"
    out_dir.mkdir(parents=True, exist_ok=True)
    concepts = load_tag_map()
    wanted = {t.upper() for t in tickers} if tickers else None
    offline_client = SecClient(cfg.paths.raw, offline=True)
    companies = resolve_universe(offline_client, cfg.universe)
    exported = 0
    for co in companies:
        if wanted and co.ticker.upper() not in wanted:
            continue
        card_path = cfg.paths.web_data / "companies" / f"{co.ticker}.json"
        st_type = "standard"
        if card_path.exists():
            card = json.loads(card_path.read_text(encoding="utf-8"))
            st_type = (card.get("identity") or {}).get("statement_type") or "standard"
        doc = extract_quarterly_company(
            co.ticker, co.filings_cik, st_type, cfg, concepts=concepts
        )
        write_json(out_dir / f"{co.ticker}.json", doc)
        exported += 1
    return {"companies_exported": exported}
