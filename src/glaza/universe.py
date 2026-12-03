"""Turn the tickers in config.yaml into CIKs (SEC's company IDs)."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Universe
from .fetch import SecClient


@dataclass(frozen=True)
class Company:
    ticker: str
    cik: int  # the registrant the ticker maps to today (identity comes from here)
    filings_cik: int  # where the 10-Ks and XBRL facts live (differs after a reorganisation)
    sec_title: str
    override_note: str | None = None


def resolve_universe(client: SecClient, universe: Universe) -> list[Company]:
    tickers = client.ticker_map()
    companies = []
    for ticker in universe.tickers:
        row = tickers.get(ticker.upper())
        if row is None:
            raise SystemExit(f"Ticker {ticker} is not in SEC's company_tickers.json")
        cik = int(row["cik_str"])
        override = universe.cik_overrides.get(ticker)
        companies.append(
            Company(
                ticker=ticker,
                cik=cik,
                filings_cik=override.filings_cik if override else cik,
                sec_title=row["title"],
                override_note=override.note if override else None,
            )
        )
    return companies
