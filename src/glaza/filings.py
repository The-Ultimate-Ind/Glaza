"""Download 10-K main documents and keep them untouched (V2).

Layout, one folder per company and fiscal year:

    data/filings/{ticker}/{fiscal_year}/
        {primary_document}.htm        the raw file exactly as SEC served it
        meta.json                     accession, dates, URL, sha256, amendments

``meta.json`` is what the rest of V2 reads. The raw file is never rewritten: if it is
already on disk with the recorded accession, it is not downloaded again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pandas as pd

from .config import ROOT
from .fetch import SecClient, filing_document_url

FILINGS_DIR = ROOT / "data" / "filings"


def filing_dir(ticker: str, fiscal_year: int, base: Path = FILINGS_DIR) -> Path:
    return base / ticker / str(fiscal_year)


def read_meta(ticker: str, fiscal_year: int, base: Path = FILINGS_DIR) -> dict[str, Any] | None:
    path = filing_dir(ticker, fiscal_year, base) / "meta.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def stored_filings(ticker: str, base: Path = FILINGS_DIR) -> list[dict[str, Any]]:
    """Every stored filing of one company, oldest first."""
    folder = base / ticker
    if not folder.exists():
        return []
    metas = [json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*/meta.json")]
    return sorted(metas, key=lambda m: m["report_date"])


def amendments_for(sub: dict[str, Any], cik: int, report_date: str) -> list[dict[str, str]]:
    """10-K/A filings for the same period: listed and flagged, never a replacement."""
    r = pd.DataFrame(sub["filings"]["recent"])
    hit = r[(r["form"] == "10-K/A") & (r["reportDate"] == report_date)]
    return [
        {
            "accession_number": a.accessionNumber,
            "filing_date": a.filingDate,
            "url": filing_document_url(cik, a.accessionNumber, a.primaryDocument),
        }
        for a in hit.itertuples()
    ]


def store_filing(
    client: SecClient,
    ticker: str,
    cik: int,
    fiscal_year: int,
    filing: dict[str, Any],
    sub: dict[str, Any],
    base: Path = FILINGS_DIR,
) -> tuple[dict[str, Any], bool]:
    """Download one 10-K if it is not stored yet. Returns (meta, downloaded?)."""
    folder = filing_dir(ticker, fiscal_year, base)
    meta = read_meta(ticker, fiscal_year, base)
    doc = folder / filing["primary_document"]
    amendments = amendments_for(sub, cik, filing["report_date"])
    if meta and meta["accession_number"] == filing["accession_number"] and doc.exists():
        if meta["amendments"] != amendments:
            meta["amendments"] = amendments
            _write_meta(folder, meta)
        return meta, False
    if meta:
        raise RuntimeError(
            f"{ticker} FY{fiscal_year} is already stored as {meta['accession_number']}; refusing "
            f"to overwrite it with {filing['accession_number']}."
        )
    content = client.get_bytes(filing["document_url"], doc)
    meta = {
        "ticker": ticker,
        "cik": cik,
        "fiscal_year": fiscal_year,
        "form": filing["form"],
        "accession_number": filing["accession_number"],
        "filing_date": filing["filing_date"],
        "report_date": filing["report_date"],
        "source_url": filing["document_url"],
        "document": filing["primary_document"],
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "amendments": amendments,
    }
    _write_meta(folder, meta)
    return meta, True


def _write_meta(folder: Path, meta: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "meta.json.part"
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp.replace(folder / "meta.json")
