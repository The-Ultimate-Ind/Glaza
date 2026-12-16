"""Processed tables -> the JSON files the website reads (validated by schemas.py)."""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from .config import Concept
from .schemas import (
    CompanyCard,
    FiscalYear,
    IndexEntry,
    LineItems,
    MetricInfo,
    Ratios,
    SiteIndex,
)

RATIO_INFO = {
    "gross_margin": ("Gross margin", "ratio", "Gross profit / revenue."),
    "operating_margin": ("Operating margin", "ratio", "Operating income / revenue."),
    "net_margin": ("Net margin", "ratio", "Net income / revenue."),
    "roe": (
        "Return on equity",
        "ratio",
        "Net income / average shareholders' equity (opening and closing). Not meaningful "
        "when equity is zero or negative.",
    ),
    "roa": ("Return on assets", "ratio", "Net income / average total assets."),
    "debt_to_equity": ("Debt to equity", "ratio", "Total debt / shareholders' equity."),
    "current_ratio": ("Current ratio", "ratio", "Current assets / current liabilities."),
    "free_cash_flow": ("Free cash flow", "USD", "Operating cash flow minus capital expenditure."),
    "revenue_yoy": ("Revenue growth", "ratio", "Revenue / prior-year revenue - 1."),
    "net_income_yoy": (
        "Net income growth",
        "ratio",
        "Net income / prior-year net income - 1. Not meaningful after a loss year.",
    ),
}


def metric_catalog(concepts: dict[str, Concept]) -> list[MetricInfo]:
    out = []
    for name in LineItems.model_fields:
        c = concepts[name]
        out.append(
            MetricInfo(
                id=name,
                label=c.label,
                unit=c.unit,
                kind="line_item",
                definition="XBRL tags, in fallback order: " + ", ".join(c.tags),
            )
        )
    for name, (label, unit, definition) in RATIO_INFO.items():
        out.append(MetricInfo(id=name, label=label, unit=unit, kind="ratio", definition=definition))
    return out


def _clean(v):
    """NaN / NaT from pandas -> None, numpy scalars -> plain Python."""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if v is pd.NaT:
        return None
    return v.item() if hasattr(v, "item") else v


def _metric(row: pd.Series) -> dict:
    return {
        "value": _clean(row["value"]),
        "unit": row["unit"],
        "status": row["status"],
        "tag": _clean(row["tag"]),
        "source_accession": _clean(row["source_accession"]),
        "note": _clean(row["note"]),
    }


def build_card(
    ticker: str,
    identity: dict,
    filings: pd.DataFrame,
    fin: pd.DataFrame,
    checks: pd.DataFrame,
    generated_at: datetime,
) -> CompanyCard:
    years = []
    for fy, g in fin.groupby("fiscal_year"):
        first = g.iloc[0]
        by_metric = {r["metric"]: _metric(r) for _, r in g.iterrows()}
        period_start = None if pd.isna(first["period_start"]) else first["period_start"].date()
        years.append(
            FiscalYear(
                fiscal_year=int(fy),
                period_start=period_start,
                period_end=first["period_end"].date(),
                line_items=LineItems(**{k: by_metric[k] for k in LineItems.model_fields}),
                ratios=Ratios(**{k: by_metric[k] for k in Ratios.model_fields}),
            )
        )
    years.sort(key=lambda y: y.period_end)

    filing_rows = []
    for r in filings.sort_values("report_date", ascending=False).to_dict("records"):
        r = {k: _clean(v) for k, v in r.items() if k != "ticker"}
        r["fiscal_year"] = None if r["fiscal_year"] is None else int(r["fiscal_year"])
        filing_rows.append(r)

    check_rows = [
        {k: _clean(v) for k, v in r.items() if k != "ticker"} for r in checks.to_dict("records")
    ]
    return CompanyCard(
        generated_at=generated_at,
        identity={k: _clean_list(v) for k, v in identity.items()},
        filings=filing_rows,
        financials=years,
        checks=check_rows,
    )


def index_entry(card: CompanyCard) -> IndexEntry:
    latest = card.financials[-1]
    li, ra = latest.line_items, latest.ratios
    return IndexEntry(
        ticker=card.identity.ticker,
        name=card.identity.name,
        sector=card.identity.sector,
        sic_description=card.identity.sic_description,
        statement_type=card.identity.statement_type,
        latest_fiscal_year=latest.fiscal_year,
        period_end=latest.period_end,
        revenue=li.revenue.value,
        net_income=li.net_income.value,
        net_margin=ra.net_margin.value,
        revenue_yoy=ra.revenue_yoy.value,
        free_cash_flow=ra.free_cash_flow.value,
        roe=ra.roe.value,
        not_meaningful=[
            name
            for name, m in (
                ("revenue", li.revenue),
                ("net_income", li.net_income),
                ("net_margin", ra.net_margin),
                ("revenue_yoy", ra.revenue_yoy),
                ("free_cash_flow", ra.free_cash_flow),
                ("roe", ra.roe),
            )
            if m.status == "not_meaningful"
        ],
        checks={
            s: sum(c.status == s for c in card.checks)
            for s in ("pass", "fail", "not_testable")
        },
        card=f"companies/{card.identity.ticker}.json",
    )


def write_json(model, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(model.model_dump_json(indent=2), encoding="utf-8")


def write_schemas(schema_dir: Path) -> None:
    schema_dir.mkdir(parents=True, exist_ok=True)
    for name, model in (("company_card", CompanyCard), ("site_index", SiteIndex)):
        (schema_dir / f"{name}.schema.json").write_text(
            json.dumps(model.model_json_schema(), indent=2), encoding="utf-8"
        )


def export_all(
    processed: Path,
    web_data: Path,
    schema_dir: Path,
    concepts: dict[str, Concept],
    data_as_of: date,
) -> SiteIndex:
    companies = pd.read_parquet(processed / "companies.parquet")
    filings = pd.read_parquet(processed / "filings.parquet")
    fin = pd.read_parquet(processed / "financials.parquet")
    checks = pd.read_csv(processed / "checks.csv")
    now = datetime.now(timezone.utc).replace(microsecond=0)

    entries = []
    for identity in companies.to_dict("records"):
        t = identity["ticker"]
        card = build_card(
            t,
            identity,
            filings[filings["ticker"] == t],
            fin[fin["ticker"] == t],
            checks[checks["ticker"] == t],
            now,
        )
        write_json(card, web_data / "companies" / f"{t}.json")
        entries.append(index_entry(card))

    max_years = int(filings.groupby("ticker").size().max()) if not filings.empty else 0
    index = SiteIndex(
        generated_at=now,
        data_as_of=data_as_of,
        companies=entries,
        fiscal_years_per_company=max_years,
        metrics=metric_catalog(concepts),
    )
    write_json(index, web_data / "index.json")
    write_schemas(schema_dir)
    return index


def export_single_company(
    ticker: str,
    processed: Path,
    web_data: Path,
    schema_dir: Path,
    concepts: dict[str, Concept],
    data_as_of: date,
) -> IndexEntry:
    """Validate & export one company card and upsert its entry into ``index.json``."""
    idx_path = web_data / "index.json"
    if not idx_path.exists():
        idx = export_all(processed, web_data, schema_dir, concepts, data_as_of)
        return next(e for e in idx.companies if e.ticker == ticker)

    companies = pd.read_parquet(processed / "companies.parquet")
    filings = pd.read_parquet(processed / "filings.parquet")
    fin = pd.read_parquet(processed / "financials.parquet")
    checks = pd.read_csv(processed / "checks.csv")
    now = datetime.now(timezone.utc).replace(microsecond=0)

    ident_rows = companies[companies["ticker"] == ticker].to_dict("records")
    if not ident_rows:
        raise ValueError(f"{ticker} not found in companies.parquet")
    card = build_card(
        ticker,
        ident_rows[0],
        filings[filings["ticker"] == ticker],
        fin[fin["ticker"] == ticker],
        checks[checks["ticker"] == ticker],
        now,
    )
    write_json(card, web_data / "companies" / f"{ticker}.json")
    entry = index_entry(card)

    idx_raw = json.loads(idx_path.read_text(encoding="utf-8"))
    idx_raw["generated_at"] = now.isoformat()
    idx_raw["data_as_of"] = data_as_of.isoformat()
    existing = [c for c in idx_raw.get("companies", []) if c.get("ticker") != ticker]
    existing.append(json.loads(entry.model_dump_json()))
    idx_raw["companies"] = existing
    idx_path.write_text(json.dumps(idx_raw, indent=2), encoding="utf-8")
    return entry


def remove_from_web_index(ticker: str, web_data: Path) -> None:
    """Drop ``ticker`` from ``web/data/index.json`` if present."""
    idx_path = web_data / "index.json"
    if not idx_path.exists():
        return
    idx_raw = json.loads(idx_path.read_text(encoding="utf-8"))
    idx_raw["companies"] = [
        c for c in idx_raw.get("companies", []) if c.get("ticker") != ticker
    ]
    idx_path.write_text(json.dumps(idx_raw, indent=2), encoding="utf-8")


def _clean_list(v):
    if hasattr(v, "tolist"):
        return [_clean(x) for x in v.tolist()]
    return _clean(v)
