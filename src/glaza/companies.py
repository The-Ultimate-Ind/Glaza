"""Company identity and 10-K filing list, read from SEC submissions JSON."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from .fetch import filing_document_url, filing_index_url
from .universe import Company


def build_identity(
    company: Company,
    sub_current: dict[str, Any],
    sub_filings: dict[str, Any],
    statement_type: str,
) -> dict[str, Any]:
    """Identity comes from the registrant the ticker maps to today; when the 10-Ks live
    under a predecessor CIK (see config.yaml cik_overrides), that CIK is recorded too."""
    sic = int(sub_current["sic"]) if sub_current.get("sic") else None
    fye = sub_current.get("fiscalYearEnd") or sub_filings.get("fiscalYearEnd")
    notes = [company.override_note] if company.override_note else []
    return {
        "ticker": company.ticker,
        "name": sub_current.get("name") or company.sec_title,
        "cik": company.cik,
        "filings_cik": company.filings_cik,
        "filings_entity_name": sub_filings.get("name"),
        "other_tickers": [t for t in sub_current.get("tickers", []) if t != company.ticker],
        "exchanges": sorted({e for e in sub_current.get("exchanges", []) if e}),
        "sic": sic,
        "sic_description": sub_current.get("sicDescription"),
        "sector": _sector(sub_current.get("ownerOrg")),
        "state_of_incorporation": sub_current.get("stateOfIncorporation") or None,
        "fiscal_year_end": f"{fye[:2]}-{fye[2:]}" if fye and len(fye) == 4 else None,
        "filer_category": sub_current.get("category") or None,
        "entity_type": sub_current.get("entityType") or None,
        "statement_type": statement_type,
        "former_names": [f["name"] for f in sub_current.get("formerNames", [])],
        "notes": notes,
    }


def annual_filings(sub_filings: dict[str, Any], cik: int, n: int) -> list[dict[str, Any]]:
    """The latest ``n`` original 10-K filings (amendments are listed separately), newest first."""
    recent = pd.DataFrame(sub_filings["filings"]["recent"])
    tenk = recent[recent["form"] == "10-K"].copy()
    tenk = tenk.sort_values("reportDate", ascending=False).drop_duplicates("reportDate").head(n)
    amended = set(recent.loc[recent["form"] == "10-K/A", "reportDate"])
    filings = []
    for row in tenk.itertuples():
        filings.append(
            {
                "accession_number": row.accessionNumber,
                "form": row.form,
                "filing_date": row.filingDate,
                "report_date": row.reportDate,
                "primary_document": row.primaryDocument,
                "document_url": filing_document_url(cik, row.accessionNumber, row.primaryDocument),
                "index_url": filing_index_url(cik, row.accessionNumber),
                "is_inline_xbrl": bool(getattr(row, "isInlineXBRL", 0)),
                "has_amendment": row.reportDate in amended,
            }
        )
    return filings


def all_filing_urls(sub_filings: dict[str, Any], cik: int) -> dict[str, str]:
    """Accession -> document URL for every filing, to link values that came from a
    later 10-K's comparative column."""
    r = sub_filings["filings"]["recent"]
    return {
        acc: filing_document_url(cik, acc, doc) if doc else filing_index_url(cik, acc)
        for acc, doc in zip(r["accessionNumber"], r["primaryDocument"], strict=True)
    }


def _sector(owner_org: str | None) -> str | None:
    """SEC's reviewing office, e.g. '06 Technology' -> 'Technology'."""
    if not owner_org:
        return None
    return re.sub(r"^\d+\s*", "", owner_org).strip() or None
