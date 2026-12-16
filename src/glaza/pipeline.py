"""V1 extraction helper imported by CLI, scripts, and dynamic ticker management."""

from __future__ import annotations

import logging
import random

import duckdb
import pandas as pd

from .companies import all_filing_urls, annual_filings, build_identity
from .config import Config, load_tag_map
from .fetch import SecClient
from .financials import build_financials, statement_type_for
from .universe import resolve_universe

log = logging.getLogger(__name__)

QA_ITEMS = [
    ("revenue", -1, "Income statement"),
    ("net_income", 1, "Income statement"),
    ("total_assets", 0, "Balance sheet"),
]


def qa_checklist(fin: pd.DataFrame, urls: dict[str, dict[str, str]]) -> pd.DataFrame:
    tickers = sorted(fin["ticker"].unique()) if not fin.empty else []
    sample = random.Random(2026).sample(tickers, min(10, len(tickers)))
    rows = []
    for ticker in sample:
        years = sorted(fin.loc[fin["ticker"] == ticker, "fiscal_year"].unique())
        for metric, pos, where in QA_ITEMS:
            fy = years[pos] if -len(years) <= pos < len(years) else years[-1]
            r = fin[
                (fin["ticker"] == ticker) & (fin["fiscal_year"] == fy) & (fin["metric"] == metric)
            ].iloc[0]
            acc = r["source_accession"]
            rows.append(
                {
                    "ticker": ticker,
                    "fiscal_year": fy,
                    "period_end": r["period_end"].date(),
                    "metric": metric,
                    "value_usd_millions": None
                    if pd.isna(r["value"])
                    else round(r["value"] / 1e6, 1),
                    "status": r["status"],
                    "xbrl_tag": r["tag"],
                    "where_to_look": where,
                    "source_filing": urls[ticker].get(acc, "") if isinstance(acc, str) else "",
                    "matches_10k": "",
                    "qa_note": "",
                }
            )
    return pd.DataFrame(rows)


def _validate_tenks_or_explain(
    ticker: str, sub_filings: dict, tenks: list[dict]
) -> None:
    """Raise a clear error when a ticker files 20-F or has no 10-Ks instead of crashing."""
    if tenks:
        return
    recent_forms = set(((sub_filings.get("filings") or {}).get("recent") or {}).get("form") or [])
    if recent_forms & {"20-F", "20-F/A", "40-F", "40-F/A"}:
        kind = "Form 20-F" if recent_forms & {"20-F", "20-F/A"} else "Form 40-F"
        raise ValueError(
            f"{ticker} is a foreign private issuer filing {kind}, not Form 10-K. "
            "Glaza currently analyzes US Form 10-K filers."
        )
    raise ValueError(f"{ticker} has no SEC Form 10-K annual filings available on EDGAR.")


def extract_company_data(
    company,
    cfg: Config,
    client: SecClient,
    concepts: dict,
) -> tuple[dict, list[dict], list[dict], list[dict], dict[str, str]]:
    """Extract identity, 10-K filings, financials, checks & filing URLs for one company."""
    n_years = cfg.universe.n_fiscal_years
    sub_current = client.submissions(company.cik, min_10k=n_years + 1)
    sub_filings = (
        sub_current
        if company.filings_cik == company.cik
        else client.submissions(company.filings_cik, min_10k=n_years + 1)
    )
    facts = client.companyfacts(company.filings_cik)

    sic = int(sub_current["sic"]) if sub_current.get("sic") else None
    stype = statement_type_for(sic, cfg.universe.statement_types)
    ident = build_identity(company, sub_current, sub_filings, stype)

    tenks = annual_filings(sub_filings, company.filings_cik, n_years)
    _validate_tenks_or_explain(company.ticker, sub_filings, tenks)
    if len(tenks) < n_years:
        log.warning("%s: only %d 10-K filings found", company.ticker, len(tenks))
    years, company_checks = build_financials(
        facts, concepts, [pd.Timestamp(f["report_date"]) for f in tenks], stype
    )
    urls = all_filing_urls(sub_filings, company.filings_cik)

    filing_rows: list[dict] = []
    by_end = {y.period_end: y.fiscal_year for y in years}
    for f in tenks:
        end = pd.Timestamp(f["report_date"])
        if by_end:
            match = min(by_end, key=lambda e: abs((e - end).days))
            fy = by_end[match] if abs((match - end).days) <= 7 else None
        else:
            fy = None
        filing_rows.append({"ticker": company.ticker, "fiscal_year": fy, **f})

    val_rows: list[dict] = []
    for y in years:
        for kind, metrics in (("line_item", y.line_items), ("ratio", y.ratios)):
            for metric, v in metrics.items():
                val_rows.append(
                    {
                        "ticker": company.ticker,
                        "fiscal_year": y.fiscal_year,
                        "period_start": y.period_start,
                        "period_end": y.period_end,
                        "kind": kind,
                        "metric": metric,
                        "value": v.value,
                        "unit": v.unit,
                        "status": v.status,
                        "tag": v.tag,
                        "source_accession": v.source_accession,
                        "source_filed": v.source_filed,
                        "note": v.note,
                    }
                )
    check_rows = [{"ticker": company.ticker, **vars(c)} for c in company_checks]
    return ident, filing_rows, val_rows, check_rows, urls


def _write_processed_tables(
    out,
    companies_df: pd.DataFrame,
    filings_df: pd.DataFrame,
    fin: pd.DataFrame,
    checks_df: pd.DataFrame,
    urls: dict[str, dict[str, str]] | None = None,
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    internal = {"liabilities_and_equity", "long_term_debt_noncurrent", "long_term_debt_current"}
    missing = fin[(fin["status"] == "missing") & ~fin["metric"].isin(internal)][
        ["ticker", "fiscal_year", "kind", "metric", "note"]
    ]
    companies_df.to_parquet(out / "companies.parquet", index=False)
    filings_df.to_parquet(out / "filings.parquet", index=False)
    fin.to_parquet(out / "financials.parquet", index=False)
    checks_df.to_csv(out / "checks.csv", index=False)
    missing.to_csv(out / "missing.csv", index=False)
    if urls is not None and not fin.empty:
        qa_checklist(fin, urls).to_csv(out / "qa_checklist.csv", index=False)

    with duckdb.connect(str(out / "analyst.duckdb")) as con:
        for name, df in (
            ("companies", companies_df),
            ("filings", filings_df),
            ("financials", fin),
            ("checks", checks_df),
        ):
            con.register("df", df)
            con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM df")
            con.unregister("df")


def extract_single_company(
    company, cfg: Config, client: SecClient | None = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Incrementally extract one company and upsert into processed Parquet/DuckDB."""
    concepts = load_tag_map()
    client = client or SecClient(cfg.paths.raw, offline=True)
    out = cfg.paths.processed
    if not (out / "companies.parquet").exists():
        return extract_all(cfg, client=client)

    ident, f_rows, v_rows, c_rows, _ = extract_company_data(company, cfg, client, concepts)
    t = company.ticker
    companies_df = pd.read_parquet(out / "companies.parquet")
    filings_df = pd.read_parquet(out / "filings.parquet")
    fin_df = pd.read_parquet(out / "financials.parquet")
    checks_df = pd.read_csv(out / "checks.csv")

    companies_df = pd.concat(
        [companies_df[companies_df["ticker"] != t], pd.DataFrame([ident])], ignore_index=True
    )
    filings_df = pd.concat(
        [filings_df[filings_df["ticker"] != t], pd.DataFrame(f_rows)], ignore_index=True
    )
    fin_df = pd.concat(
        [fin_df[fin_df["ticker"] != t], pd.DataFrame(v_rows)], ignore_index=True
    )
    checks_df = pd.concat(
        [checks_df[checks_df["ticker"] != t], pd.DataFrame(c_rows)], ignore_index=True
    )
    _write_processed_tables(out, companies_df, filings_df, fin_df, checks_df)
    return fin_df[fin_df["ticker"] == t], checks_df[checks_df["ticker"] == t]


def extract_all(cfg: Config, client: None | SecClient = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Extract V1 financials, ratios, checks, Parquet tables, and DuckDB from cached SEC JSON."""
    concepts = load_tag_map()
    client = client or SecClient(cfg.paths.raw, offline=True)
    out = cfg.paths.processed

    companies, filings, values, checks, urls = [], [], [], [], {}
    for company in resolve_universe(client, cfg.universe):
        ident, f_rows, v_rows, c_rows, u_map = extract_company_data(
            company, cfg, client, concepts
        )
        companies.append(ident)
        filings.extend(f_rows)
        values.extend(v_rows)
        checks.extend(c_rows)
        urls[company.ticker] = u_map

    companies_df = pd.DataFrame(companies)
    filings_df = pd.DataFrame(filings)
    fin = pd.DataFrame(values)
    checks_df = pd.DataFrame(checks)
    _write_processed_tables(out, companies_df, filings_df, fin, checks_df, urls=urls)
    return fin, checks_df
