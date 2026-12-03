"""The contract between the Python pipeline and the website.

The website reads:

* ``web/data/index.json``               -> :class:`SiteIndex` (home and compare pages)
* ``web/data/companies/<TICKER>.json``  -> :class:`CompanyCard` (one company page)

Units: money in USD (not millions), EPS in USD per share, ratios as fractions
(0.25 = 25%). The website formats them.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "0.2.0"

Status = Literal["reported", "derived", "computed", "missing", "not_meaningful"]
Unit = Literal["USD", "USD/shares", "shares", "ratio"]
StatementType = Literal["standard", "bank", "insurer"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metric(Strict):
    """One number and its provenance."""

    value: float | None
    unit: Unit
    status: Status
    tag: str | None = Field(None, description="XBRL tag the value came from (reported values)")
    source_accession: str | None = Field(None, description="Filing that reported the value")
    note: str | None = None


class LineItems(Strict):
    revenue: Metric
    cost_of_revenue: Metric
    gross_profit: Metric
    operating_income: Metric
    net_income: Metric
    eps_basic: Metric
    eps_diluted: Metric
    weighted_diluted_shares: Metric
    total_assets: Metric
    current_assets: Metric
    total_liabilities: Metric
    current_liabilities: Metric
    equity: Metric
    equity_incl_nci: Metric
    cash: Metric
    long_term_debt: Metric
    short_term_debt: Metric
    total_debt: Metric
    operating_cash_flow: Metric
    capex: Metric
    shares_outstanding: Metric


class Ratios(Strict):
    gross_margin: Metric
    operating_margin: Metric
    net_margin: Metric
    roe: Metric
    roa: Metric
    debt_to_equity: Metric
    current_ratio: Metric
    free_cash_flow: Metric
    revenue_yoy: Metric
    net_income_yoy: Metric


class FiscalYear(Strict):
    fiscal_year: int = Field(description="The company's own fiscal year label")
    period_start: date | None
    period_end: date
    line_items: LineItems
    ratios: Ratios


class Check(Strict):
    name: Literal["balance_sheet", "gross_profit", "eps"]
    fiscal_year: int
    status: Literal["pass", "fail", "not_testable"]
    detail: str


class Filing(Strict):
    accession_number: str
    form: str
    filing_date: date
    report_date: date
    fiscal_year: int | None
    primary_document: str
    document_url: str = Field(description="The 10-K itself on sec.gov")
    index_url: str
    is_inline_xbrl: bool
    has_amendment: bool


class Identity(Strict):
    ticker: str
    name: str
    cik: int
    filings_cik: int = Field(
        description="CIK the 10-Ks are filed under (differs after a reorganisation)"
    )
    filings_entity_name: str | None
    other_tickers: list[str]
    exchanges: list[str]
    sic: int | None
    sic_description: str | None
    sector: str | None = Field(description="SEC reviewing office, e.g. 'Technology'")
    state_of_incorporation: str | None
    fiscal_year_end: str | None = Field(description="MM-DD")
    filer_category: str | None
    entity_type: str | None
    statement_type: StatementType
    former_names: list[str]
    notes: list[str]


class CompanyCard(Strict):
    schema_version: str = SCHEMA_VERSION
    generated_at: datetime
    identity: Identity
    filings: list[Filing] = Field(description="Newest first")
    financials: list[FiscalYear] = Field(description="Oldest first, ready for charts")
    checks: list[Check]


class MetricInfo(Strict):
    id: str
    label: str
    unit: Unit
    kind: Literal["line_item", "ratio"]
    definition: str


class IndexEntry(Strict):
    ticker: str
    name: str
    sector: str | None
    sic_description: str | None
    statement_type: StatementType
    latest_fiscal_year: int
    period_end: date
    revenue: float | None
    net_income: float | None
    net_margin: float | None
    revenue_yoy: float | None
    free_cash_flow: float | None
    roe: float | None
    not_meaningful: list[str] = Field(
        description="Metric ids above that are null because they are not meaningful for "
        "this company (shown as n/m), as opposed to not reported"
    )
    checks: dict[Literal["pass", "fail", "not_testable"], int] = Field(
        description="Data-check results across all fiscal years in the card"
    )
    card: str = Field(description="Path of the company card, relative to index.json")


class SiteIndex(Strict):
    schema_version: str = SCHEMA_VERSION
    generated_at: datetime
    data_as_of: date = Field(description="Date the SEC data was downloaded")
    fiscal_years_per_company: int
    companies: list[IndexEntry]
    metrics: list[MetricInfo]
